"""Small HTTP bridge for IndexTTS2.

Run with the model's own Python environment:

    python adapters/index_tts2_server.py --config checkpoints/config.yaml \
        --model-dir checkpoints --port 18100

It deliberately keeps IndexTTS2/torch out of the workbench process.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import tempfile
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _seed_everything(seed: int) -> None:
    random.seed(seed)
    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except Exception:
        pass


def _infer(tts, text, ref_audio, emo_text, seed, emo_alpha, duration_factor, output_path):
    _seed_everything(seed)
    kwargs = {
        "spk_audio_prompt": ref_audio,
        "text": text,
        "output_path": output_path,
        "verbose": False,
    }
    if emo_text:
        kwargs["use_emo_text"] = True
        kwargs["emo_text"] = emo_text
        kwargs["emo_alpha"] = emo_alpha
    if duration_factor and duration_factor != 1.0:
        kwargs["duration_factor"] = duration_factor
    try:
        return tts.infer(**kwargs)
    except TypeError:
        # Older 2.x builds may not expose duration_factor/emo_alpha in every
        # signature; retry with the conservative core arguments.
        kwargs.pop("duration_factor", None)
        kwargs.pop("emo_alpha", None)
        return tts.infer(**kwargs)


def build_handler(tts):
    class Handler(BaseHTTPRequestHandler):
        server_version = "IndexTTS2Bridge/1.0"

        def log_message(self, fmt, *args):
            print(fmt % args, flush=True)

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self._json(200, {"status": "ok", "adapter": "index_tts2"})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/synthesize":
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                text = str(data.get("text") or "").strip()
                ref = Path(str(data.get("ref_audio") or "")).resolve()
                if not text:
                    raise ValueError("text 不能为空")
                if not ref.is_file():
                    raise ValueError(f"参考音频不存在: {ref}")
                seed = int(data.get("seed") or 0)
                if seed <= 0:
                    seed = random.randint(1, 2_147_483_647)
                emo_text = str(data.get("emo_text") or "").strip()
                emo_alpha = float(data.get("emo_alpha") or 0.6)
                duration_factor = float(data.get("duration_factor") or 1.0)

                with tempfile.NamedTemporaryFile(
                    suffix=".wav", prefix="index_tts2_", delete=False
                ) as handle:
                    output = Path(handle.name)
                try:
                    _infer(
                        tts,
                        text,
                        str(ref),
                        emo_text,
                        seed,
                        emo_alpha,
                        duration_factor,
                        str(output),
                    )
                    body = output.read_bytes()
                finally:
                    try:
                        output.unlink(missing_ok=True)
                    except OSError:
                        pass
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Seed", str(seed))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:  # noqa: BLE001 - reported to the app
                traceback.print_exc()
                self._json(500, {"error": str(exc) or exc.__class__.__name__})

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--fp16", action="store_true")
    parser.add_argument("--deepspeed", action="store_true")
    args = parser.parse_args()

    os.environ.setdefault("PYTHONUTF8", "1")
    from indextts.infer_v2 import IndexTTS2

    print(f"loading IndexTTS2 config={args.config} model_dir={args.model_dir}", flush=True)
    tts = IndexTTS2(
        cfg_path=args.config,
        model_dir=args.model_dir,
        use_fp16=bool(args.fp16),
        use_cuda_kernel=False,
        use_deepspeed=bool(args.deepspeed),
    )
    print("IndexTTS2 model loaded", flush=True)
    server = ThreadingHTTPServer((args.host, args.port), build_handler(tts))
    server.daemon_threads = True
    print(f"IndexTTS2 bridge listening on http://{args.host}:{args.port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
