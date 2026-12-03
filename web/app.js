(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const NO_REFERENCE_VOICE_ID = "__no_reference__";
  const audio = $("audio");
  const canvas = $("waveCanvas");
  const ctx = canvas.getContext("2d");

  const MODES = [
    {
      id: "dub",
      kicker: "MODE 01",
      name: "配音",
      sub: "单句试音",
      meta: "单句试音 · 情绪与音色控制",
      description: "写下情绪和台词，生成单句配音，试听、保存或导出 WAV。",
      tags: ["情绪控制", "seed 复现", "历史作品"],
    },
    {
      id: "lab",
      kicker: "MODE 02",
      name: "音色工坊",
      sub: "描述生成",
      meta: "描述生成 · 三个候选 · 保存音色",
      description: "用自然语言描述声音，生成三个候选，试听后保存为可复用的音色。",
      tags: ["自然语言", "3 个候选", "音色库"],
    },
  ];

  const MODE_ICONS = {
    dub: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/></svg>',
    lab: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.7 5.3L19 10l-5.3 1.7L12 17l-1.7-5.3L5 10l5.3-1.7Z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8Z"/></svg>',
  };

  const state = {
    voice: null,
    voices: [],
    selectedVoiceId: null,
    engine: null,
    currentTake: null,
    library: { recent: [], saved: [] },
    models: [],
    defaultModelId: null,
    modelCandidates: [],
    modelImportPath: "",
    environments: [],
    envJobId: null,
    envJobTimer: null,
    pendingModelAction: null,
    envPack: null,
    seedFavorites: [],
    lastSeed: null,
    favoriteSeed: null,
    auditionAudio: null,
    mode: "dub",
    modePanelOpener: null,
    designMeta: null,
    designBatch: null,
    designCandidates: [],
    designBusy: false,
    designAudio: null,
    designPlayingIndex: null,
    designSaved: new Map(),
    pendingDesignIndex: null,
    busy: false,
    generationId: null,
    cancelRequested: false,
    designGenerationId: null,
    designCancelRequested: false,
    alertOpener: null,
    alertOnConfirm: null,
    alertOnCancel: null,
    performanceAutoRetryUsed: false,
    autoRetryNext: false,
    limits: { device: null, models: {} },
    detecting: false,
    progress: 0,
    statusTimer: null,
    toastTimer: null,
    dragging: false,
  };

  const els = {
    enginePill: $("enginePill"),
    engineText: $("engineText"),
    statusDot: $("statusDot"),
    modeModal: $("modeModal"),
    modeModalClose: $("modeModalClose"),
    modePicker: $("modePicker"),
    voiceModal: $("voiceModal"),
    voiceList: $("voiceList"),
    voiceClose: $("voiceClose"),
    voiceSelect: $("voiceSelect"),
    voiceSettingsBtn: $("voiceSettingsBtn"),
    voiceAuditionBtn: $("voiceAuditionBtn"),
    importFolderBtn: $("importFolderBtn"),
    importFileBtn: $("importFileBtn"),
    importStatus: $("importStatus"),
    emotion: $("emotion"),
    text: $("text"),
    emotionCount: $("emotionCount"),
    textCount: $("textCount"),
    segmentHint: $("segmentHint"),
    factModel: $("factModel"),
    factChunk: $("factChunk"),
    autoChunkToggle: $("autoChunkToggle"),
    chunkCharsInput: $("chunkCharsInput"),
    detectLimitBtn: $("detectLimitBtn"),
    chunkEnabledHint: $("chunkEnabledHint"),
    chunkDisabledHint: $("chunkDisabledHint"),
    dubFooter: $("dubFooter"),
    modelSelect: $("modelSelect"),
    modelSettingsBtn: $("modelSettingsBtn"),
    labModelSettingsBtn: $("labModelSettingsBtn"),
    modelModal: $("modelModal"),
    modelModalClose: $("modelModalClose"),
    modelList: $("modelList"),
    modelImportBtn: $("modelImportBtn"),
    modelImportGgufBtn: $("modelImportGgufBtn"),
    modelImportStatus: $("modelImportStatus"),
    environmentStatus: $("environmentStatus"),
    envInstallModal: $("envInstallModal"),
    envInstallClose: $("envInstallClose"),
    envInstallConfirm: $("envInstallConfirm"),
    envInstallCancel: $("envInstallCancel"),
    envInstallSub: $("envInstallSub"),
    envInstallLabel: $("envInstallLabel"),
    envInstallPhase: $("envInstallPhase"),
    envProgressBar: $("envProgressBar"),
    envInstallMessage: $("envInstallMessage"),
    modelCandidateModal: $("modelCandidateModal"),
    modelCandidateClose: $("modelCandidateClose"),
    modelCandidateSub: $("modelCandidateSub"),
    modelCandidateList: $("modelCandidateList"),
    modelCandidateConfirm: $("modelCandidateConfirm"),
    modelCandidateCancel: $("modelCandidateCancel"),
    seedInput: $("seedInput"),
    seedRandomBtn: $("seedRandomBtn"),
    seedLastBtn: $("seedLastBtn"),
    seedFavoriteSelect: $("seedFavoriteSelect"),
    guidanceInput: $("guidanceInput"),
    temperatureInput: $("temperatureInput"),
    topKInput: $("topKInput"),
    gapInput: $("gapInput"),
    seedStar: $("seedStar"),
    seedModal: $("seedModal"),
    seedModalClose: $("seedModalClose"),
    seedModalSeed: $("seedModalSeed"),
    seedNoteInput: $("seedNoteInput"),
    seedFavSave: $("seedFavSave"),
    seedFavRemove: $("seedFavRemove"),
    generateBtn: $("generateBtn"),
    cancelGenerateBtn: $("cancelGenerateBtn"),
    alertModal: $("alertModal"),
    alertTitle: $("alertTitle"),
    alertMessage: $("alertMessage"),
    alertClose: $("alertClose"),
    alertConfirm: $("alertConfirm"),
    alertOk: $("alertOk"),
    alertReminder: $("alertReminder"),
    alertReminderWrap: $("alertReminderWrap"),
    generateLabel: $("generateLabel"),
    generateNote: $("generateNote"),
    clearBtn: $("clearBtn"),
    advancedSettings: $("advancedSettings"),
    quickRow: $("quickRow"),
    previewEmpty: $("previewEmpty"),
    previewContent: $("previewContent"),
    takeTag: $("takeTag"),
    playBtn: $("playBtn"),
    timeLabel: $("timeLabel"),
    metaDuration: $("metaDuration"),
    metaChunks: $("metaChunks"),
    metaElapsed: $("metaElapsed"),
    metaSeed: $("metaSeed"),
    previewEmotion: $("previewEmotion"),
    previewText: $("previewText"),
    previewVoice: $("previewVoice"),
    saveBtn: $("saveBtn"),
    exportBtn: $("exportBtn"),
    regenBtn: $("regenBtn"),
    exportHint: $("exportHint"),
    engineError: $("engineError"),
    engineErrorText: $("engineErrorText"),
    retryBtn: $("retryBtn"),
    historyList: $("historyList"),
    savedList: $("savedList"),
    recentCount: $("recentCount"),
    savedCount: $("savedCount"),
    refreshBtn: $("refreshBtn"),
    toast: $("toast"),
    waveProgress: $("waveProgress"),
    voiceLab: $("voiceLab"),
    labDescription: $("labDescription"),
    labDescriptionCount: $("labDescriptionCount"),
    labText: $("labText"),
    labTextCount: $("labTextCount"),
    labDefaultTextBtn: $("labDefaultTextBtn"),
    labModelSelect: $("labModelSelect"),
    labFactCount: $("labFactCount"),
    labFactMax: $("labFactMax"),
    labFooter: $("labFooter"),
    labSeed: $("labSeed"),
    labSeedRandomBtn: $("labSeedRandomBtn"),
    labGenerateBtn: $("labGenerateBtn"),
    labCancelBtn: $("labCancelBtn"),
    labGenerateLabel: $("labGenerateLabel"),
    labBatchTag: $("labBatchTag"),
    labEmpty: $("labEmpty"),
    labCandidates: $("labCandidates"),
    labOutputActions: $("labOutputActions"),
    labRegenerateBtn: $("labRegenerateBtn"),
    labOutputHint: $("labOutputHint"),
    saveVoiceModal: $("saveVoiceModal"),
    saveVoiceClose: $("saveVoiceClose"),
    saveVoiceSub: $("saveVoiceSub"),
    saveVoiceName: $("saveVoiceName"),
    saveVoiceNote: $("saveVoiceNote"),
    saveVoiceConfirm: $("saveVoiceConfirm"),
    saveVoiceCancel: $("saveVoiceCancel"),
  };

  // ------------------------------------------------------------------ helpers

  function formatTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
    const total = Math.floor(seconds);
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  }

  function toast(message, isError = false) {
    els.toast.textContent = message;
    els.toast.classList.toggle("error", isError);
    els.toast.classList.add("show");
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(
      () => els.toast.classList.remove("show"),
      3200
    );
  }

  function selectedModel() {
    if (!state.models.length) return null;
    const id = els.modelSelect.value || state.defaultModelId;
    return state.models.find((model) => model.id === id) || state.models[0];
  }

  function currentModelId() {
    return els.modelSelect.value || state.defaultModelId || "";
  }

  function detectionFor(modelId) {
    const models = (state.limits && state.limits.models) || {};
    return models[modelId] || null;
  }

  function currentDetection() {
    return detectionFor(currentModelId());
  }

  function autoChunkEnabled() {
    return !els.autoChunkToggle || els.autoChunkToggle.checked;
  }

  function currentChunkChars() {
    const raw = Number(els.chunkCharsInput.value);
    if (Number.isFinite(raw) && raw >= 1) return Math.floor(raw);
    const detection = currentDetection();
    return detection ? Number(detection.limit) : 0;
  }

  function renderAdaptiveCopy() {
    const model = selectedModel();
    const modelName = model ? model.name : "模型加载中";
    const rate = model && model.sampleRate
      ? `${Math.round(model.sampleRate / 1000)} kHz`
      : "音频格式由模型决定";
    els.factModel.textContent = modelName;
    const limit = currentChunkChars();
    els.factChunk.textContent = autoChunkEnabled()
      ? limit
        ? `自动 ${limit} 字 / 段`
        : "自动分段 · 待设字数"
      : "整句生成";
    if (els.dubFooter) {
      els.dubFooter.textContent = `${modelName} · ${rate} · 本地推理`;
    }
    if (els.labFooter) {
      els.labFooter.textContent = `${modelName} · ${rate} · 保存为参考音`;
    }
    if (els.labFactMax) {
      els.labFactMax.textContent = "长度随模型与设备";
    }
    if (els.labFactCount) {
      const count = (state.designMeta && state.designMeta.count) || 3;
      els.labFactCount.innerHTML = `<b>${count}</b> 个候选`;
    }
  }

  function renderChunkControls() {
    const on = autoChunkEnabled();
    const detection = currentDetection();
    const detectedLimit = detection ? Number(detection.limit) || 0 : 0;
    const raw = Number(els.chunkCharsInput.value);
    if (detectedLimit && Number.isFinite(raw) && raw > detectedLimit) {
      els.chunkCharsInput.value = String(detectedLimit);
    }
    els.chunkCharsInput.max = detectedLimit ? String(detectedLimit) : "9999";
    els.chunkCharsInput.disabled = !on || state.detecting;
    els.chunkCharsInput.placeholder = detectedLimit ? String(detectedLimit) : "手动设置";
    els.chunkCharsInput.title = detectedLimit
      ? `本机检测上限 ${detectedLimit} 字；留空则按上限分段`
      : "手动设置每段字数";
    els.chunkEnabledHint.hidden = !on;
    els.chunkDisabledHint.hidden = on;
    if (els.detectLimitBtn) {
      els.detectLimitBtn.disabled = !on || state.detecting || state.busy;
      els.detectLimitBtn.textContent = state.detecting ? "检测中…" : "自动检测";
      els.detectLimitBtn.classList.toggle("is-detecting", state.detecting);
    }
    if (!on) {
      els.segmentHint.textContent = "整句一次生成，不限制字数";
      els.chunkEnabledHint.textContent = "可手动填字数，或点「自动检测」";
    } else if (state.detecting) {
      els.segmentHint.textContent = "正在检测本机稳定字数…";
      els.chunkEnabledHint.textContent = "检测中，通常需要 1–2 分钟…";
    } else if (!detectedLimit) {
      els.segmentHint.textContent = "手动设置每段字数，或点「自动检测」";
      els.chunkEnabledHint.textContent = "可手动填字数，或点「自动检测」";
    } else {
      const limit = currentChunkChars() || detectedLimit;
      els.segmentHint.textContent = `每段约 ${limit} 字；本机检测上限 ${detectedLimit} 字`;
      els.chunkEnabledHint.textContent = `本机上限 ${detectedLimit} 字${
        detection.deviceLabel ? ` · ${detection.deviceLabel}` : ""
      }`;
    }
    if (els.labText) {
      els.labText.removeAttribute("maxlength");
      els.labTextCount.textContent = `${[...els.labText.value].length} 字`;
    }
    updateGenerateState();
    renderAdaptiveCopy();
  }

  async function loadLimits() {
    try {
      const data = await api("/api/limits");
      state.limits = {
        device: data.device || null,
        models: data.limits || {},
      };
    } catch (error) {
      console.warn(error);
      state.limits = { device: null, models: {} };
    }
    renderChunkControls();
  }

  async function ensureDetectionForModel(modelId, interactive = false, force = false) {
    if (!modelId) return null;
    if (state.detecting) return detectionFor(modelId);
    const existing = detectionFor(modelId);
    if (existing && !force) return existing;
    const model = state.models.find((item) => item.id === modelId);
    if (!model) return null;
    state.detecting = true;
    renderChunkControls();
    if (interactive) toast("正在检测本机稳定字数，可能需要 1–2 分钟…");
    try {
      const data = await api("/api/detect-limit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          modelId,
          voiceId: isNoReferenceSelected()
            ? undefined
            : state.selectedVoiceId || undefined,
        }),
      });
      const record = data.detection;
      if (!record || !record.limit) throw new Error("检测没有返回有效字数");
      state.limits = state.limits || { device: data.device || null, models: {} };
      state.limits.models[modelId] = record;
      if (data.device) state.limits.device = data.device;
      if (currentModelId() === modelId) {
        els.chunkCharsInput.value = String(record.limit);
      }
      toast(`本机检测：${record.limit} 字 / 段`);
      return record;
    } catch (error) {
      if (!isCancelledError(error)) {
        showAlert(
          `${error.message || "检测失败"}。你仍可手动填写每段字数后再生成。`,
          true,
          "本机字数检测失败"
        );
      }
      return null;
    } finally {
      state.detecting = false;
      renderChunkControls();
    }
  }

  async function api(path, options = {}) {
    let response;
    try {
      response = await fetch(path, options);
    } catch (error) {
      throw new Error("本地服务连接中断，请重试");
    }
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok || (data && data.ok === false)) {
      const error = new Error((data && data.error) || `请求失败（HTTP ${response.status}）`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data || {};
  }

  function updateCounts() {
    const emotionLength = [...els.emotion.value].length;
    const textLength = [...els.text.value].length;
    els.emotionCount.textContent = `${emotionLength} / 200`;
    els.textCount.textContent = `${textLength} 字`;
    els.emotionCount.classList.toggle("warn", emotionLength > 180);
    els.textCount.classList.remove("warn");

    if (autoChunkEnabled()) {
      const limit = currentChunkChars();
      if (state.detecting) {
        els.segmentHint.textContent = "正在检测本机稳定字数…";
      } else if (!limit) {
        els.segmentHint.textContent = "按标点切分；填好每段字数后生效";
      } else {
        const chunks = Math.max(1, Math.ceil(textLength / limit));
        els.segmentHint.textContent = textLength
          ? `约 ${chunks} 段，每段约 ${limit} 字`
          : `每段约 ${limit} 字`;
      }
    } else {
      els.segmentHint.textContent = "整句一次生成";
    }
    syncQuickActive();
    updateGenerateState();
  }

  function syncQuickActive() {
    const current = els.emotion.value.trim();
    [...els.quickRow.querySelectorAll("button")].forEach((button) => {
      button.classList.toggle("active", button.dataset.emotion === current);
    });
  }

  function updateGenerateState() {
    const hasText = els.text.value.trim().length > 0;
    const engineDown = state.engine && state.engine.state === "error";
    els.generateBtn.disabled =
      state.busy || state.detecting || !hasText || engineDown;
    if (els.clearBtn) els.clearBtn.disabled = state.busy;
    if (els.cancelGenerateBtn) {
      els.cancelGenerateBtn.hidden = !state.busy;
      els.cancelGenerateBtn.disabled = false;
    }
    els.regenBtn.disabled = state.busy || !state.currentTake;
    els.saveBtn.disabled = state.busy || !state.currentTake;
    els.exportBtn.disabled = state.busy || !state.currentTake;
  }

  // ------------------------------------------------------------------- voice

  const VOICE_STORAGE_KEY = "breeze-workbench.voice";

  function voiceInitial(voice) {
    const name = String(voice.name || voice.id || "V").replace(/[（(].*$/, "").trim();
    return Array.from(name)[0] || "V";
  }

  function voiceById(voiceId) {
    return state.voices.find((voice) => voice.id === voiceId) || null;
  }

  function isNoReferenceSelected() {
    return (
      state.selectedVoiceId === NO_REFERENCE_VOICE_ID ||
      (els.voiceSelect && els.voiceSelect.value === NO_REFERENCE_VOICE_ID)
    );
  }

  function applyVoice(voice) {
    if (!voice) return;
    state.voice = voice;
    state.selectedVoiceId = voice.id;
    if (els.voiceSettingsBtn) {
      els.voiceSettingsBtn.title = `音色库 · ${voice.name || voice.id}`;
      els.voiceSettingsBtn.setAttribute(
        "aria-label",
        `音色库与导入，当前音色 ${voice.name || voice.id}`
      );
    }
    renderVoiceSelect();
    renderVoiceList();
  }

  function renderVoiceSelect() {
    if (!els.voiceSelect) return;
    const current = state.selectedVoiceId;
    const model = selectedModel();
    const noReferenceSupported = !model || model.capabilities?.design !== false;
    if (!noReferenceSupported && current === NO_REFERENCE_VOICE_ID) {
      const fallback = state.voices[0];
      if (fallback) {
        selectVoice(fallback.id, false, false);
        toast("当前模型不支持无参考音色，已切换回参考音色", true);
        return;
      }
    }
    els.voiceSelect.innerHTML = "";
    const noReference = document.createElement("option");
    noReference.value = NO_REFERENCE_VOICE_ID;
    noReference.textContent = "无参考音色（随机）";
    noReference.title = "不加载参考音频；每次用随机音色描述生成";
    noReference.disabled = !noReferenceSupported;
    els.voiceSelect.appendChild(noReference);
    if (state.voices.length) {
      for (const voice of state.voices) {
        const option = document.createElement("option");
        option.value = voice.id;
        option.textContent = `${voice.name || voice.id}${voice.isDefault ? " · 默认" : ""}`;
        els.voiceSelect.appendChild(option);
      }
    } else {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "还没有可用音色";
      option.disabled = true;
      els.voiceSelect.appendChild(option);
    }
    let value = NO_REFERENCE_VOICE_ID;
    if (current === NO_REFERENCE_VOICE_ID) {
      value = NO_REFERENCE_VOICE_ID;
    } else if (voiceById(current)) {
      value = current;
    } else if (state.voices.length) {
      value = state.voices[0].id;
    }
    els.voiceSelect.value = value;
    els.voiceAuditionBtn.disabled =
      value === NO_REFERENCE_VOICE_ID || !voiceById(value);
  }

  function resetAuditionButton() {
    if (!els.voiceAuditionBtn) return;
    els.voiceAuditionBtn.textContent = "试听";
    els.voiceAuditionBtn.classList.remove("playing");
    els.voiceAuditionBtn.setAttribute("aria-pressed", "false");
  }

  function stopVoiceAudition() {
    if (state.auditionAudio) {
      state.auditionAudio.pause();
      state.auditionAudio = null;
    }
    resetAuditionButton();
  }

  function toggleVoiceAudition() {
    if (isNoReferenceSelected()) {
      toast("无参考音色没有参考音频可试听；直接生成即可", true);
      return;
    }
    const voice = voiceById(state.selectedVoiceId) || state.voice;
    if (!voice) {
      toast("请先选择音色", true);
      return;
    }
    if (state.auditionAudio) {
      stopVoiceAudition();
      return;
    }
    const src =
      voice.refUrl || `/api/voices/${encodeURIComponent(voice.id)}/ref.wav`;
    const player = new Audio(src);
    state.auditionAudio = player;
    els.voiceAuditionBtn.textContent = "停止";
    els.voiceAuditionBtn.classList.add("playing");
    els.voiceAuditionBtn.setAttribute("aria-pressed", "true");
    player.addEventListener("ended", () => {
      if (state.auditionAudio !== player) return;
      state.auditionAudio = null;
      resetAuditionButton();
    });
    player.addEventListener("error", () => {
      if (state.auditionAudio === player) state.auditionAudio = null;
      resetAuditionButton();
      toast("参考音加载失败，请重新导入音色", true);
    });
    player.play().catch(() => {
      if (state.auditionAudio === player) state.auditionAudio = null;
      resetAuditionButton();
      toast("试听失败，请检查音色参考音频", true);
    });
  }

  function renderVoiceList() {
    if (!els.voiceList) return;
    els.voiceList.innerHTML = "";
    const noReferenceRow = document.createElement("div");
    noReferenceRow.className = "voice-row";
    if (isNoReferenceSelected()) noReferenceRow.classList.add("current");
    const noReferenceMain = document.createElement("button");
    noReferenceMain.type = "button";
    noReferenceMain.className = "voice-row-main";
    noReferenceMain.innerHTML = `
      <span class="voice-avatar">无</span>
      <span class="voice-row-copy">
        <strong>无参考音色（随机）</strong>
        <span>不加载参考音频；每次按 seed 随机音色描述</span>
      </span>
      <span class="voice-row-actions">
        <span class="voice-current">${isNoReferenceSelected() ? "当前" : "使用"}</span>
      </span>`;
    noReferenceMain.addEventListener("click", () =>
      selectVoice(NO_REFERENCE_VOICE_ID)
    );
    noReferenceRow.appendChild(noReferenceMain);
    els.voiceList.appendChild(noReferenceRow);
    if (!state.voices.length) {
      const empty = document.createElement("p");
      empty.className = "voice-empty";
      empty.textContent = "还没有可用音色；仍可使用无参考音色生成。";
      els.voiceList.appendChild(empty);
      return;
    }
    for (const voice of state.voices) {
      const row = document.createElement("div");
      row.className = "voice-row";
      if (voice.id === state.selectedVoiceId) row.classList.add("current");

      const main = document.createElement("button");
      main.type = "button";
      main.className = "voice-row-main";
      main.innerHTML = `
        <span class="voice-avatar"></span>
        <span class="voice-row-copy">
          <strong></strong>
          <span></span>
        </span>
        <span class="voice-row-actions">
          <span class="voice-current">${voice.id === state.selectedVoiceId ? "当前" : "使用"}</span>
        </span>`;
      main.querySelector(".voice-avatar").textContent = voiceInitial(voice);
      main.querySelector(".voice-row-copy strong").textContent =
        `${voice.name || voice.id}${voice.isDefault ? " · 默认" : ""}`;
      main.querySelector(".voice-row-copy span").textContent =
        voice.baseInstruct || voice.description || voice.refText || "参考音色";
      main.addEventListener("click", () => selectVoice(voice.id));
      row.appendChild(main);

      if (!voice.isDefault) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "voice-delete";
        remove.textContent = "删除";
        remove.title = `从音色库删除 ${voice.name || voice.id}`;
        remove.addEventListener("click", () => deleteVoice(voice));
        row.appendChild(remove);
      }
      els.voiceList.appendChild(row);
    }
  }

  async function deleteVoice(voice) {
    if (!voice || voice.isDefault) {
      toast("默认音色不能删除", true);
      return;
    }
    const confirmed = window.confirm(
      `删除音色「${voice.name || voice.id}」？\n参考音频和音色清单会一起从音色库移除，此操作不可撤销。`
    );
    if (!confirmed) return;
    try {
      const data = await api("/api/voices/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: voice.id }),
      });
      state.voices = data.voices || [];
      if (voice.id === state.selectedVoiceId) {
        const fallback =
          state.voices.find((item) => item.id === data.default) || state.voices[0];
        if (fallback) {
          applyVoice(fallback);
          try {
            window.localStorage.setItem(VOICE_STORAGE_KEY, fallback.id);
          } catch (error) {
            // ignore storage failures
          }
        } else {
          state.voice = null;
          state.selectedVoiceId = null;
          renderVoiceSelect();
        }
      }
      renderVoiceList();
      toast(`已删除音色：${voice.name || voice.id}`);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function openVoiceModal() {
    els.voiceModal.hidden = false;
    els.importStatus.textContent = "";
    els.importStatus.className = "import-status";
    renderVoiceList();
    els.voiceClose.focus();
  }

  function closeVoiceModal() {
    els.voiceModal.hidden = true;
  }

  function selectVoice(voiceId, announce = true, close = true) {
    if (voiceId === NO_REFERENCE_VOICE_ID) {
      const model = selectedModel();
      if (model && model.capabilities?.design === false) {
        toast("当前模型不支持无参考音色，请选择 Breeze 模型", true);
        return;
      }
      stopVoiceAudition();
      state.voice = null;
      state.selectedVoiceId = NO_REFERENCE_VOICE_ID;
      if (els.voiceSettingsBtn) {
        els.voiceSettingsBtn.title = "音色库 · 无参考音色";
        els.voiceSettingsBtn.setAttribute(
          "aria-label",
          "音色库与导入，当前为无参考音色"
        );
      }
      renderVoiceSelect();
      renderVoiceList();
      try {
        window.localStorage.setItem(VOICE_STORAGE_KEY, NO_REFERENCE_VOICE_ID);
      } catch (error) {
        // localStorage can be unavailable in restricted webviews.
      }
      if (close) closeVoiceModal();
      if (announce) toast("已切换为无参考音色（每次随机）");
      return;
    }
    const voice = voiceById(voiceId);
    if (!voice) return;
    stopVoiceAudition();
    applyVoice(voice);
    try {
      window.localStorage.setItem(VOICE_STORAGE_KEY, voice.id);
    } catch (error) {
      // localStorage can be unavailable in restricted webviews.
    }
    if (close) closeVoiceModal();
    if (announce) toast(`已切换音色：${voice.name || voice.id}`);
  }

  async function loadVoices() {
    try {
      const data = await api("/api/voices");
      state.voices = data.voices || [];
      let stored = null;
      try {
        stored = window.localStorage.getItem(VOICE_STORAGE_KEY);
      } catch (error) {
        stored = null;
      }
      if (stored === NO_REFERENCE_VOICE_ID) {
        selectVoice(NO_REFERENCE_VOICE_ID, false, false);
        return;
      }
      const selected =
        state.voices.find((voice) => voice.id === stored) ||
        state.voices.find((voice) => voice.id === data.default) ||
        state.voices[0];
      if (selected) applyVoice(selected);
      else {
        state.selectedVoiceId = NO_REFERENCE_VOICE_ID;
        state.voice = null;
        renderVoiceSelect();
        renderVoiceList();
      }
    } catch (error) {
      console.warn(error);
    }
  }

  function setImportStatus(message, kind = "") {
    els.importStatus.textContent = message;
    els.importStatus.className = `import-status${kind ? ` ${kind}` : ""}`;
  }

  async function importVoice(kind) {
    const bridge = window.pywebview && window.pywebview.api;
    const picker =
      kind === "folder"
        ? bridge && bridge.pick_import_folder
        : bridge && bridge.pick_import_file;
    if (!picker) {
      setImportStatus("导入需要在桌面应用窗口中使用。", "error");
      return;
    }
    setImportStatus("正在打开选择器…");
    try {
      const result =
        kind === "folder"
          ? await bridge.pick_import_folder()
          : await bridge.pick_import_file();
      if (!result || result.cancelled) {
        setImportStatus("");
        return;
      }
      if (!result.ok || !result.path) {
        throw new Error(result.error || "没有取得文件路径");
      }
      setImportStatus("正在读取音色…");
      const data = await api("/api/voices/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: result.path }),
      });
      state.voices = data.voices || state.voices;
      if (data.voice) {
        applyVoice(data.voice);
        try {
          window.localStorage.setItem(VOICE_STORAGE_KEY, data.voice.id);
        } catch (error) {
          // ignore storage failures
        }
      }
      renderVoiceList();
      setImportStatus(`已导入：${data.voice ? data.voice.name : "新音色"}`, "ok");
      toast(`已导入音色：${data.voice ? data.voice.name : "新音色"}`);
    } catch (error) {
      setImportStatus(error.message, "error");
      toast(error.message, true);
    }
  }

  // ---------------------------------------------------------- audio settings

  function seedLabel(seed, note = "") {
    return note ? `${seed} · ${note}` : String(seed);
  }

  function updateSeedStar() {
    const take = state.currentTake;
    const raw = take ? take.seed : null;
    const seed = raw === null || raw === undefined ? null : Number(raw);
    if (seed !== null && !Number.isFinite(seed)) {
      els.seedStar.disabled = true;
      return;
    }
    const active = seed !== null && state.seedFavorites.some((item) => item.seed === seed);
    els.seedStar.disabled = seed === null;
    els.seedStar.textContent = active ? "★" : "☆";
    els.seedStar.classList.toggle("active", active);
    els.seedStar.title = active ? "编辑这个 seed 的收藏" : "收藏这个 seed";
  }

  async function loadModels() {
    try {
      const previous = els.modelSelect.value;
      const data = await api("/api/models");
      state.models = data.models || [];
      state.defaultModelId = data.default || null;
      els.modelSelect.innerHTML = "";
      for (const model of state.models) {
        const option = document.createElement("option");
        option.value = model.id;
        option.textContent = `${model.name || model.id} · ${adapterLabel(model)}${model.available === false ? "（未接入）" : ""}`;
        els.modelSelect.appendChild(option);
      }
      const selected =
        previous ||
        state.defaultModelId ||
        (state.models[0] && state.models[0].id) ||
        "";
      els.modelSelect.value = selected;
      if (els.labModelSelect) {
        els.labModelSelect.innerHTML = "";
        const designModels = state.models.filter(
          (model) => model.capabilities?.design !== false
        );
        const designDefaults = designModels.length ? designModels : state.models;
        for (const model of designDefaults) {
          const option = document.createElement("option");
          option.value = model.id;
          option.textContent = `${model.name || model.id} · ${adapterLabel(model)}${model.available === false ? "（未接入）" : ""}`;
          els.labModelSelect.appendChild(option);
        }
        const designSelected =
          designDefaults.find((model) => model.id === selected)?.id ||
          designDefaults.find((model) => model.id === state.defaultModelId)?.id ||
          (designDefaults[0] && designDefaults[0].id) ||
          "";
        els.labModelSelect.value = designSelected;
      }
      renderChunkControls();
      renderVoiceSelect();
      renderModelList();
      await loadLimits();
    } catch (error) {
      console.warn(error);
      state.models = [];
      els.modelSelect.innerHTML =
        '<option value="breeze_tts_2_q4_0">Breeze TTS 2 · Q4_0</option>';
      if (els.labModelSelect) {
        els.labModelSelect.innerHTML =
          '<option value="breeze_tts_2_q4_0">Breeze TTS 2 · Q4_0</option>';
      }
      renderChunkControls();
      renderVoiceSelect();
      renderModelList();
      await loadLimits();
    }
  }

  function adapterLabel(model) {
    return model && model.adapter === "index_tts2" ? "IndexTTS2" : "Breeze";
  }

  function modelLabel(model) {
    return `${model.name || model.id}${model.available === false ? "（文件缺失）" : ""}`;
  }

  function renderModelList() {
    if (!els.modelList) return;
    els.modelList.innerHTML = "";
    if (!state.models.length) {
      els.modelList.innerHTML =
        '<p class="setting-hint">还没有可用模型。请选择一个模型文件夹导入。</p>';
      return;
    }
    const current = els.modelSelect.value || state.defaultModelId;
    for (const model of state.models) {
      const row = document.createElement("div");
      row.className = "model-row" + (model.id === current ? " is-current" : "");
      const copy = document.createElement("div");
      copy.className = "model-row-copy";
      const name = document.createElement("strong");
      name.textContent = model.name || model.id;
      const detail = document.createElement("span");
      const bits = [
        adapterLabel(model),
        model.id,
        "字数由本机检测",
        model.available === false ? "文件缺失" : "文件可用",
      ];
      detail.textContent = bits.join(" · ");
      detail.title = model.path || "";
      copy.append(name, detail);

      const meta = document.createElement("div");
      meta.className = "model-row-meta";
      const badge = document.createElement("span");
      badge.className = "model-badge" + (model.available === false ? "" : " ok");
      badge.textContent = model.default
        ? "默认"
        : model.available === false
          ? "缺失"
          : "已导入";
      meta.appendChild(badge);
      if (!model.default) {
        const remove = document.createElement("button");
        remove.className = "model-delete";
        remove.type = "button";
        remove.textContent = "删除";
        remove.title = "仅从模型库移除，不删除磁盘文件";
        remove.addEventListener("click", () => deleteModel(model));
        meta.appendChild(remove);
      }
      row.append(copy, meta);
      els.modelList.appendChild(row);
    }
  }

  function openModelModal() {
    renderModelList();
    renderEnvironmentStatus();
    els.modelModal.hidden = false;
    document.body.classList.add("modal-open");
    els.modelModalClose.focus();
  }

  async function loadEnvironments() {
    try {
      const data = await api("/api/environments");
      state.environments = data.environments || [];
    } catch (error) {
      console.warn(error);
      state.environments = [];
    }
    renderEnvironmentStatus();
    return state.environments;
  }

  function environmentLabel(pack) {
    return pack.label || pack.id || "运行环境";
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`;
    if (value >= 1024 ** 2) return `${Math.round(value / 1024 ** 2)} MB`;
    if (value >= 1024) return `${Math.round(value / 1024)} KB`;
    return `${value} B`;
  }

  function renderEnvironmentStatus() {
    if (!els.environmentStatus) return;
    const packs = state.environments || [];
    if (!packs.length) {
      els.environmentStatus.textContent = "没有可用的运行环境清单。";
      els.environmentStatus.className = "environment-status is-missing";
      return;
    }
    const pack = packs.find((item) => item.adapter === "breeze") || packs[0];
    const ready = Boolean(pack.installed);
    els.environmentStatus.textContent = ready
      ? `运行环境已就绪：${environmentLabel(pack)}`
      : `首次导入 ${pack.adapter || "该品牌"} 模型需要安装运行环境：${environmentLabel(pack)}（${formatBytes(pack.archiveSize)}）`;
    els.environmentStatus.className = `environment-status ${ready ? "is-ready" : "is-missing"}`;
  }

  function setEnvProgress(job) {
    const percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
    if (els.envProgressBar) els.envProgressBar.style.width = `${percent}%`;
    if (els.envInstallPhase) els.envInstallPhase.textContent = job.phase || "处理中";
    if (els.envInstallMessage) {
      els.envInstallMessage.textContent =
        job.error || job.message || `正在${job.phase || "安装环境"}… ${percent}%`;
    }
    const bar = els.envProgressBar?.parentElement;
    if (bar) bar.setAttribute("aria-valuenow", String(percent));
  }

  function openEnvInstall(pack, ggufPath, kind = "gguf") {
    state.envPack = pack;
    state.pendingModelAction = { kind, path: ggufPath };
    state.pendingGgufPath = ggufPath;
    if (els.envInstallLabel) els.envInstallLabel.textContent = environmentLabel(pack);
    if (els.envInstallSub) {
      els.envInstallSub.textContent = `模型「${ggufPath.split(/[\\/]/).pop()}」需要 ${environmentLabel(pack)}。程序会解压并校验环境包。`;
    }
    if (kind.startsWith("folder") && els.envInstallSub) {
      const targetName = String(ggufPath).split(/[\\\\/]/).pop();
      els.envInstallSub.textContent = `文件夹「${targetName}」需要 ${environmentLabel(pack)}。程序会解压并校验环境包。`;
    }
    if (els.envInstallConfirm) {
      els.envInstallConfirm.disabled = false;
      els.envInstallConfirm.textContent = "安装并继续";
    }
    if (els.envInstallCancel) els.envInstallCancel.textContent = "取消";
    if (els.envInstallPhase) els.envInstallPhase.textContent = "准备中";
    if (els.envInstallMessage) els.envInstallMessage.textContent = "确认后开始安装运行环境。";
    setEnvProgress({ percent: 0, phase: "准备中" });
    els.envInstallModal.hidden = false;
    document.body.classList.add("modal-open");
    els.envInstallConfirm?.focus();
  }

  function closeEnvInstall(clearPending = true) {
    if (state.envJobTimer) {
      clearInterval(state.envJobTimer);
      state.envJobTimer = null;
    }
    if (clearPending) {
      state.pendingModelAction = null;
      state.pendingGgufPath = "";
      state.envPack = null;
    }
    if (els.envInstallModal) els.envInstallModal.hidden = true;
    if (els.modelModal.hidden) document.body.classList.remove("modal-open");
  }

  async function resumePendingModelAction() {
    const action = state.pendingModelAction;
    state.pendingModelAction = null;
    if (!action) return;
    if (action.kind === "gguf") {
      await importGguf(action.path);
    } else if (action.kind === "folder") {
      await scanModelFolderPath(action.path);
    } else if (action.kind === "folder-import") {
      state.modelImportPath = action.path;
      await importModelKeys(action.keys || []);
    }
  }

  async function pollEnvironmentJob(jobId) {
    if (!jobId) return;
    try {
      const data = await api(`/api/environments/jobs/${jobId}`);
      const job = data.job || {};
      setEnvProgress(job);
      if (job.state === "done") {
        if (state.envJobTimer) {
          clearInterval(state.envJobTimer);
          state.envJobTimer = null;
        }
        await loadEnvironments();
        if (els.envInstallConfirm) {
          els.envInstallConfirm.disabled = false;
          els.envInstallConfirm.textContent = "已安装";
        }
        if (els.envInstallCancel) els.envInstallCancel.textContent = "关闭";
        const action = state.pendingModelAction || (state.pendingGgufPath ? { kind: "gguf", path: state.pendingGgufPath } : null);
        state.pendingGgufPath = "";
        if (action) {
          closeEnvInstall(false);
          state.pendingModelAction = action;
          await resumePendingModelAction();
        }
      } else if (job.state === "error") {
        if (state.envJobTimer) {
          clearInterval(state.envJobTimer);
          state.envJobTimer = null;
        }
        if (els.envInstallConfirm) {
          els.envInstallConfirm.disabled = false;
          els.envInstallConfirm.textContent = "重试";
        }
      }
    } catch (error) {
      if (els.envInstallMessage) els.envInstallMessage.textContent = error.message;
    }
  }

  async function startEnvironmentInstall() {
    if (!state.envPack) return;
    if (els.envInstallConfirm) {
      els.envInstallConfirm.disabled = true;
      els.envInstallConfirm.textContent = "正在安装…";
    }
    if (els.envInstallCancel) els.envInstallCancel.textContent = "取消";
    if (els.envInstallMessage) els.envInstallMessage.textContent = "正在准备环境包…";
    try {
      const data = await api(`/api/environments/${encodeURIComponent(state.envPack.id)}/install`, {
        method: "POST",
      });
      state.envJobId = data.jobId;
      setEnvProgress(data.job || {});
      if (state.envJobTimer) clearInterval(state.envJobTimer);
      state.envJobTimer = setInterval(() => pollEnvironmentJob(state.envJobId), 500);
    } catch (error) {
      if (els.envInstallMessage) els.envInstallMessage.textContent = error.message;
      if (els.envInstallConfirm) {
        els.envInstallConfirm.disabled = false;
        els.envInstallConfirm.textContent = "重试";
      }
    }
  }

  async function importGguf(path) {
    if (!path) return;
    els.modelImportStatus.textContent = "正在导入 GGUF 模型…";
    els.modelImportStatus.className = "import-status";
    try {
      const data = await api("/api/models/import-gguf", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      });
      const imported = data.imported || [];
      await loadModels();
      if (imported.length) {
        els.modelSelect.value = imported[0].id;
        if (els.labModelSelect) els.labModelSelect.value = imported[0].id;
        renderChunkControls();
        renderModelList();
      }
      els.modelImportStatus.textContent = `已导入 ${imported.length} 个模型。`;
      els.modelImportStatus.className = "import-status ok";
      toast(`已导入模型：${imported.map((model) => model.name || model.id).join("、")}`);
    } catch (error) {
      if (error.data?.environmentRequired) {
        openEnvInstall(error.data.pack, path);
        return;
      }
      els.modelImportStatus.textContent = error.message;
      els.modelImportStatus.className = "import-status error";
      toast(error.message, true);
    }
  }

  async function pickGgufFile() {
    let picked;
    try {
      picked = await window.pywebview.api.pick_gguf_file();
    } catch (error) {
      els.modelImportStatus.textContent = "无法打开 GGUF 文件选择器";
      els.modelImportStatus.className = "import-status error";
      return;
    }
    if (!picked || !picked.ok || !picked.path) {
      if (picked && picked.error) {
        els.modelImportStatus.textContent = picked.error;
        els.modelImportStatus.className = "import-status error";
      }
      return;
    }
    els.modelImportStatus.textContent = "正在检查模型…";
    els.modelImportStatus.className = "import-status";
    try {
      const data = await api("/api/models/inspect-gguf", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: picked.path }),
      });
      const environment = data.environment;
      if (!environment) {
        els.modelImportStatus.textContent =
          "没有该模型的使用环境。请把对应环境包放入 environments/ 并配置 manifest。";
        els.modelImportStatus.className = "import-status error";
        toast("没有该模型的使用环境", true);
        return;
      }
      if (data.environmentRequired) {
        openEnvInstall(environment, picked.path);
        return;
      }
      await importGguf(picked.path);
    } catch (error) {
      els.modelImportStatus.textContent = error.message;
      els.modelImportStatus.className = "import-status error";
      toast(error.message, true);
    }
  }

  function closeModelModal() {
    els.modelModal.hidden = true;
    if (els.modelCandidateModal.hidden) {
      document.body.classList.remove("modal-open");
    }
  }

  function closeModelCandidateModal() {
    els.modelCandidateModal.hidden = true;
    state.modelCandidates = [];
    state.modelImportPath = "";
    if (els.modelModal.hidden) document.body.classList.remove("modal-open");
  }

  function showModelCandidates(candidates, path) {
    state.modelCandidates = candidates;
    state.modelImportPath = path;
    els.modelCandidateSub.textContent =
      `在文件夹中找到 ${candidates.length} 个模型，请选择要导入的模型。`;
    els.modelCandidateList.innerHTML = "";
    candidates.forEach((candidate, index) => {
      const label = document.createElement("label");
      label.className = "model-candidate";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = candidate.key;
      checkbox.checked = index === 0;
      checkbox.addEventListener("change", updateModelCandidateConfirm);
      const copy = document.createElement("div");
      copy.className = "model-candidate-copy";
      const name = document.createElement("strong");
      name.textContent = candidate.name || candidate.id;
      const detail = document.createElement("span");
      detail.textContent = `${adapterLabel(candidate)} · ${candidate.id} · ${candidate.sizeLabel || "—"} · 字数由生成时检测`;
      const pathLine = document.createElement("span");
      pathLine.textContent = candidate.key;
      copy.append(name, detail, pathLine);
      label.append(checkbox, copy);
      els.modelCandidateList.appendChild(label);
    });
    updateModelCandidateConfirm();
    els.modelCandidateModal.hidden = false;
    document.body.classList.add("modal-open");
    els.modelCandidateClose.focus();
  }

  function updateModelCandidateConfirm() {
    const checked = els.modelCandidateList.querySelectorAll(
      'input[type="checkbox"]:checked'
    );
    els.modelCandidateConfirm.disabled = checked.length === 0;
  }

  async function importModelKeys(keys) {
    if (!state.modelImportPath) return;
    els.modelImportStatus.textContent = "正在导入模型…";
    els.modelImportStatus.className = "import-status";
    try {
      const data = await api("/api/models/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: state.modelImportPath, keys }),
      });
      const imported = data.imported || [];
      closeModelCandidateModal();
      await loadModels();
      if (imported.length) {
        els.modelSelect.value = imported[0].id;
        if (els.labModelSelect) els.labModelSelect.value = imported[0].id;
        renderChunkControls();
        renderModelList();
      }
      els.modelImportStatus.textContent = `已导入 ${imported.length} 个模型。`;
      els.modelImportStatus.className = "import-status ok";
      toast(`已导入模型：${imported.map((model) => model.name).join("、")}`);
    } catch (error) {
      if (error.data?.environmentRequired) {
        openEnvInstall(error.data.pack, state.modelImportPath, "folder-import");
        state.pendingModelAction = {
          kind: "folder-import",
          path: state.modelImportPath,
          keys,
        };
        return;
      }
      els.modelImportStatus.textContent = error.message;
      els.modelImportStatus.className = "import-status error";
      toast(error.message, true);
    }
  }

  async function scanModelFolder() {
    let picked;
    try {
      picked = await window.pywebview.api.pick_import_folder();
    } catch (error) {
      els.modelImportStatus.textContent = "无法打开文件夹选择器";
      els.modelImportStatus.className = "import-status error";
      return;
    }
    if (!picked || !picked.ok || !picked.path) {
      if (picked && picked.error) {
        els.modelImportStatus.textContent = picked.error;
        els.modelImportStatus.className = "import-status error";
      }
      return;
    }
    await scanModelFolderPath(picked.path);
  }

  async function scanModelFolderPath(folderPath) {
    els.modelImportStatus.textContent = "正在扫描模型文件夹…";
    els.modelImportStatus.className = "import-status";
    try {
      const data = await api("/api/models/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: folderPath }),
      });
      if (data.environmentRequired) {
        openEnvInstall(data.environment, folderPath, "folder");
        return;
      }
      const candidates = data.candidates || [];
      if (candidates.length === 1) {
        state.modelImportPath = folderPath;
        await importModelKeys([candidates[0].key]);
      } else if (candidates.length > 1) {
        showModelCandidates(candidates, folderPath);
      } else {
        els.modelImportStatus.textContent = "没有找到可导入的模型";
        els.modelImportStatus.className = "import-status error";
      }
    } catch (error) {
      els.modelImportStatus.textContent = error.message;
      els.modelImportStatus.className = "import-status error";
    }
  }

  async function deleteModel(model) {
    const ok = window.confirm(
      `从模型库移除「${model.name || model.id}」？\n` +
        "只删除登记，不会删除磁盘上的模型文件。"
    );
    if (!ok) return;
    try {
      await api("/api/models/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: model.id }),
      });
      await loadModels();
      renderModelList();
      toast(`已移除模型：${model.name || model.id}`);
    } catch (error) {
      toast(error.message, true);
    }
  }


  async function loadSeedFavorites() {
    try {
      const data = await api("/api/seed-favorites");
      state.seedFavorites = data.favorites || [];
      renderSeedFavorites();
      updateSeedStar();
    } catch (error) {
      console.warn(error);
    }
  }

  function renderSeedFavorites() {
    const current = els.seedFavoriteSelect.value;
    els.seedFavoriteSelect.innerHTML = "";
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = state.seedFavorites.length ? "选择…" : "还没有收藏";
    els.seedFavoriteSelect.appendChild(placeholder);
    for (const item of state.seedFavorites) {
      const option = document.createElement("option");
      option.value = String(item.seed);
      option.textContent = seedLabel(item.seed, item.note);
      els.seedFavoriteSelect.appendChild(option);
    }
    if (state.seedFavorites.some((item) => String(item.seed) === current)) {
      els.seedFavoriteSelect.value = current;
    }
  }

  function setSeed(value, clearFavorite = true) {
    els.seedInput.value = value === null || value === undefined ? "" : String(value);
    if (clearFavorite) els.seedFavoriteSelect.value = "";
  }

  function readNumberSetting(input, label, min, max, fallback) {
    const raw = input.value.trim();
    if (!raw) return fallback;
    const value = Number(raw);
    if (!Number.isFinite(value) || value < min || value > max) {
      throw new Error(`${label} 需要在 ${min}–${max} 之间`);
    }
    return value;
  }

  function readAudioSettings() {
    const rawSeed = els.seedInput.value.trim();
    let seed = null;
    if (rawSeed) {
      const value = Number(rawSeed);
      if (!Number.isInteger(value) || value < 1 || value > 2147483647) {
        throw new Error("Seed 需要是 1–2147483647 的整数，或留空随机");
      }
      seed = value;
    }
    const autoChunk = autoChunkEnabled();
    const chunkChars = currentChunkChars();
    if (autoChunk && !chunkChars) {
      throw new Error("请设置每段字数，或先点「自动检测」");
    }
    return {
      seed,
      noReference: isNoReferenceSelected(),
      modelId: els.modelSelect.value || state.defaultModelId || undefined,
      autoChunk,
      chunkChars,
      guidanceScale: readNumberSetting(els.guidanceInput, "guidance", 1, 10, 3),
      temperature: readNumberSetting(els.temperatureInput, "temperature", 0.1, 2, 0.9),
      topK: Math.round(readNumberSetting(els.topKInput, "top_k", 1, 200, 50)),
      gapMs: Math.round(readNumberSetting(els.gapInput, "段间停顿", 0, 2000, 400)),
    };
  }

  function applyAudioSettings(take) {
    if (!take) return;
    setSeed(take.seed);
    const historyDetection = take.modelId ? detectionFor(take.modelId) : null;
    const historyChunk = Number(take.chunkChars);
    els.autoChunkToggle.checked =
      typeof take.autoChunk === "boolean" ? take.autoChunk : false;
    if (Number.isFinite(historyChunk) && historyChunk >= 1) {
      els.chunkCharsInput.value = String(Math.floor(historyChunk));
    } else if (historyDetection) {
      els.chunkCharsInput.value = String(historyDetection.limit);
    } else {
      els.chunkCharsInput.value = "";
    }
    if (take.modelId) {
      const known = state.models.some((model) => model.id === take.modelId);
      if (known) els.modelSelect.value = take.modelId;
    }
    if (take.noReference) {
      selectVoice(NO_REFERENCE_VOICE_ID, false, false);
    } else if (take.voiceId && voiceById(take.voiceId)) {
      selectVoice(take.voiceId, false, false);
    }
    renderChunkControls();
    els.guidanceInput.value = Number.isFinite(Number(take.guidanceScale))
      ? take.guidanceScale
      : 3;
    els.temperatureInput.value = Number.isFinite(Number(take.temperature))
      ? take.temperature
      : 0.9;
    els.topKInput.value = Number.isFinite(Number(take.topK)) ? take.topK : 50;
    els.gapInput.value = Number.isFinite(Number(take.gapMs)) ? take.gapMs : 400;
    updateSeedStar();
  }

  function openSeedFavorite() {
    const take = state.currentTake;
    if (!take || !Number.isFinite(Number(take.seed))) {
      toast("先生成一条配音，才能收藏它的 seed", true);
      return;
    }
    const seed = Number(take.seed);
    const favorite = state.seedFavorites.find((item) => item.seed === seed);
    state.favoriteSeed = seed;
    els.seedModalSeed.textContent = favorite
      ? `seed ${seed} · 已收藏`
      : `seed ${seed}`;
    els.seedNoteInput.value = favorite ? favorite.note || "" : "";
    els.seedFavSave.textContent = favorite ? "更新备注" : "收藏";
    els.seedFavRemove.hidden = !favorite;
    els.seedModal.hidden = false;
    els.seedNoteInput.focus();
  }

  function closeSeedModal() {
    els.seedModal.hidden = true;
    state.favoriteSeed = null;
  }

  async function saveSeedFavorite() {
    if (state.favoriteSeed === null) return;
    const seed = state.favoriteSeed;
    els.seedFavSave.disabled = true;
    try {
      const data = await api("/api/seed-favorites", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          seed,
          note: els.seedNoteInput.value.trim(),
        }),
      });
      state.seedFavorites = data.favorites || [];
      renderSeedFavorites();
      updateSeedStar();
      closeSeedModal();
      toast(`已收藏 seed ${seed}`);
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.seedFavSave.disabled = false;
    }
  }

  async function removeSeedFavorite() {
    if (state.favoriteSeed === null) return;
    els.seedFavRemove.disabled = true;
    try {
      const data = await api("/api/seed-favorites/remove", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ seed: state.favoriteSeed }),
      });
      state.seedFavorites = data.favorites || [];
      renderSeedFavorites();
      updateSeedStar();
      closeSeedModal();
      toast("已取消收藏");
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.seedFavRemove.disabled = false;
    }
  }

  function newGenerationId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID().replace(/-/g, "").slice(0, 32);
    }
    return `g${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  }

  const PERFORMANCE_NOTICE_KEY = "breeze-workbench.performance-notice";
  const PERFORMANCE_NOTICE_ALWAYS = "always";

  function performanceNoticeMode() {
    try {
      return window.localStorage.getItem(PERFORMANCE_NOTICE_KEY) === PERFORMANCE_NOTICE_ALWAYS
        ? PERFORMANCE_NOTICE_ALWAYS
        : "ask";
    } catch (error) {
      return "ask";
    }
  }

  function setPerformanceNoticeMode(mode) {
    try {
      window.localStorage.setItem(
        PERFORMANCE_NOTICE_KEY,
        mode === PERFORMANCE_NOTICE_ALWAYS ? PERFORMANCE_NOTICE_ALWAYS : "ask"
      );
    } catch (error) {
      // localStorage can be unavailable in restricted webviews.
    }
  }

  function showAlert(message, error = true, title = "") {
    if (!els.alertModal) {
      toast(message, error);
      return;
    }
    state.alertOpener =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    state.alertOnConfirm = null;
    state.alertOnCancel = null;
    els.alertTitle.textContent = title || (error ? "生成没有完成" : "请留意");
    els.alertMessage.textContent = message;
    els.alertModal.classList.toggle("is-error", error);
    if (els.alertConfirm) els.alertConfirm.hidden = true;
    if (els.alertReminderWrap) els.alertReminderWrap.hidden = true;
    els.alertOk.textContent = "知道了";
    els.alertOk.className = "btn btn-primary";
    els.alertModal.hidden = false;
    window.setTimeout(() => els.alertClose && els.alertClose.focus(), 30);
  }

  function showPerformancePrompt(message, onConfirm, onCancel) {
    if (!els.alertModal) {
      if (window.confirm(message)) {
        if (onConfirm) onConfirm();
      } else if (onCancel) {
        onCancel();
      }
      return;
    }
    state.alertOpener =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    state.alertOnConfirm = onConfirm || null;
    state.alertOnCancel = onCancel || null;
    els.alertTitle.textContent = "性能不足，生成被中断";
    els.alertMessage.textContent = message;
    els.alertModal.classList.add("is-error");
    if (els.alertConfirm) els.alertConfirm.hidden = !onConfirm;
    els.alertOk.textContent = onConfirm ? "取消" : "知道了";
    els.alertOk.className = onConfirm ? "btn btn-ghost" : "btn btn-primary";
    if (els.alertReminderWrap) els.alertReminderWrap.hidden = !onConfirm;
    if (els.alertReminder) els.alertReminder.value = performanceNoticeMode();
    els.alertModal.hidden = false;
    window.setTimeout(() => {
      if (onConfirm && els.alertConfirm) els.alertConfirm.focus();
      else if (els.alertClose) els.alertClose.focus();
    }, 30);
  }

  function closeAlert() {
    if (!els.alertModal) return;
    els.alertModal.hidden = true;
    state.alertOnConfirm = null;
    state.alertOnCancel = null;
    if (state.alertOpener && document.contains(state.alertOpener)) {
      state.alertOpener.focus();
    }
    state.alertOpener = null;
  }

  function dismissAlert() {
    const cancel = state.alertOnCancel;
    closeAlert();
    if (cancel) cancel();
  }

  function confirmAlert() {
    const confirm = state.alertOnConfirm;
    closeAlert();
    if (confirm) confirm();
  }

  function isPerformanceFailure(error) {
    return /failed to allocate|out of memory|decoder graph|oom|显存|内存不足|超时|timeout|http 500|http 503|500|503/i.test(
      String((error && error.message) || error || "")
    );
  }

  function isCancelledError(error) {
    return Boolean(
      error &&
        (/已取消生成|已请求取消/.test(String(error.message || "")) ||
          (error.status === 409 && /取消/.test(String(error.message || ""))))
    );
  }

  function reportGenerationFailure(error, kind = "dub", retry = null) {
    if (isCancelledError(error)) {
      toast(kind === "design" ? "已取消音色生成" : "已取消配音生成");
      return;
    }
    if (isPerformanceFailure(error)) {
      const message =
        `${error.message || "生成失败"}\n\n这通常是当前设备的性能边界。可以：\n` +
        `• 减少单次字数，或开启自动分段并降低每段字数\n` +
        `• 关闭其他占用 GPU 的程序后重试\n` +
        `• 换用更小的模型或量化版本`;
      if (
        retry &&
        performanceNoticeMode() === PERFORMANCE_NOTICE_ALWAYS &&
        !state.performanceAutoRetryUsed
      ) {
        state.performanceAutoRetryUsed = true;
        state.autoRetryNext = true;
        toast("性能不足，正在按「始终允许」自动重试一次…", true);
        window.setTimeout(retry, 60);
        return;
      }
      const retried = state.performanceAutoRetryUsed
        ? "\n\n已按「始终允许」自动重试一次，仍然失败。"
        : "";
      showPerformancePrompt(message + retried, retry, () => {
        toast(kind === "design" ? "已取消音色生成" : "已取消本次生成");
      });
      return;
    }
    toast(error.message || "生成失败", true);
    if (/引擎|模型|启动|连接/i.test(String(error.message || ""))) loadStatus();
  }

  async function cancelGeneration(kind = "dub") {
    const design = kind === "design";
    const id = design ? state.designGenerationId : state.generationId;
    if (!id) {
      toast("当前没有正在进行的生成");
      return;
    }
    if (design) {
      state.designCancelRequested = true;
    } else {
      state.cancelRequested = true;
    }
    const button = design ? els.labCancelBtn : els.cancelGenerateBtn;
    if (button) {
      button.disabled = true;
      const label = button.querySelector("span");
      if (label) label.textContent = "取消中…";
    }
    try {
      const data = await api(
        design ? "/api/design/cancel" : "/api/generate/cancel",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ generationId: id }),
        }
      );
      if (data && data.cancelled) {
        toast("已请求取消，正在停止当前生成");
      } else if (data && data.message) {
        toast(data.message);
      }
    } catch (error) {
      toast(error.message || "取消失败", true);
      if (button) button.disabled = false;
    }
  }

  function setBusy(busy) {
    state.busy = busy;
    if (busy) state.cancelRequested = false;
    els.generateBtn.classList.toggle("loading", busy);
    els.generateLabel.textContent = busy ? "正在生成…" : "生成配音";
    els.generateNote.textContent = busy
      ? "正在合成。首次生成会装载模型；单段过长或显存不足时自动降级，不会硬性阻断。"
      : "首次生成会装载模型；单段过长或显存不足时自动降级，不会硬性阻断。";
    if (els.cancelGenerateBtn) {
      els.cancelGenerateBtn.hidden = !busy;
      els.cancelGenerateBtn.disabled = false;
      const label = els.cancelGenerateBtn.querySelector("span");
      if (label) label.textContent = "取消";
    }
    renderChunkControls();
    updateGenerateState();
  }

  // ------------------------------------------------------------------- status

  async function loadStatus() {
    window.clearTimeout(state.statusTimer);
    try {
      const data = await api("/api/status");
      state.engine = data.engine;
      state.voice = data.voice;
      if (!state.selectedVoiceId && data.voice) {
        applyVoice(data.voice);
      }
      renderEngine(data.engine);
      if (data.engine && data.engine.state === "starting") {
        state.statusTimer = window.setTimeout(loadStatus, 1400);
      }
      updateGenerateState();
      updateLabGenerateState();
    } catch (error) {
      state.engine = { state: "error", error: error.message, detail: "服务不可用" };
      renderEngine(state.engine);
      updateGenerateState();
      updateLabGenerateState();
    }
  }

  function renderEngine(engine) {
    const status = (engine && engine.state) || "idle";
    els.enginePill.classList.remove("ready", "starting", "error");
    els.enginePill.classList.add(
      status === "ready" ? "ready" : status === "error" ? "error" : "starting"
    );

    if (status === "ready") {
      els.engineText.textContent = `引擎就绪 · ${engine.port || ""}`.trim();
      els.engineError.hidden = true;
      return;
    }
    if (status === "starting") {
      els.engineText.textContent = engine.detail || "正在启动引擎…";
      els.engineError.hidden = true;
      return;
    }

    els.engineText.textContent = status === "error" ? "引擎未就绪" : "引擎未启动";
    if (status === "error") {
      els.engineError.hidden = false;
      els.engineErrorText.textContent =
        engine.error || engine.detail || "请检查模型路径或 GPU 资源占用。";
    } else {
      els.engineError.hidden = true;
    }
  }

  async function retryEngine() {
    els.retryBtn.disabled = true;
    els.engineText.textContent = "正在重试…";
    els.engineError.hidden = true;
    try {
      await api("/api/engine/retry", { method: "POST" });
      state.engine = { state: "starting", detail: "正在启动引擎…" };
      renderEngine(state.engine);
      state.statusTimer = window.setTimeout(loadStatus, 1200);
    } catch (error) {
      toast(error.message, true);
      els.engineError.hidden = false;
    } finally {
      els.retryBtn.disabled = false;
    }
  }

  // ----------------------------------------------------------------- generate

  async function generate() {
    if (state.busy) return;
    const autoRetry = Boolean(state.autoRetryNext);
    state.autoRetryNext = false;
    if (!autoRetry) state.performanceAutoRetryUsed = false;
    const text = els.text.value.trim();
    if (!text) {
      toast("先写一句要配音的台词", true);
      els.text.focus();
      return;
    }
    if (state.engine && state.engine.state === "error") {
      toast("引擎尚未就绪，请先点右上角重试", true);
      return;
    }

    let settings;
    try {
      settings = readAudioSettings();
    } catch (error) {
      toast(error.message, true);
      return;
    }
    const textLength = [...text].length;
    if (settings.autoChunk && textLength > settings.chunkChars) {
      toast(
        `文本 ${textLength} 字，超过每段约 ${settings.chunkChars} 字；将自动分段生成，不会阻断`
      );
    }

    const generationId = newGenerationId();
    state.generationId = generationId;
    setBusy(true);
    els.exportHint.textContent = "";
    try {
      const data = await api("/api/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          generationId,
          emotion: els.emotion.value,
          text,
          voiceId: settings.noReference
            ? undefined
            : state.selectedVoiceId || undefined,
          noReference: settings.noReference,
          modelId: settings.modelId,
          autoChunk: settings.autoChunk,
          chunkChars: settings.chunkChars,
          seed: settings.seed,
          guidanceScale: settings.guidanceScale,
          temperature: settings.temperature,
          topK: settings.topK,
          gapMs: settings.gapMs,
        }),
      });
      state.lastSeed = data.take.seed;
      renderTake(data.take, true);
      const detection = currentDetection();
      const actualChunk = Number(data.take.chunkChars) || 0;
      if (settings.autoChunk && data.take.degraded) {
        const adjusted = Math.max(1, actualChunk || 0);
        if (adjusted && adjusted < currentChunkChars()) {
          els.chunkCharsInput.value = String(adjusted);
          renderChunkControls();
        }
      }
      await loadLibrary();
      if (data.take.degraded) {
        if (
          settings.autoChunk &&
          detection &&
          actualChunk > 0 &&
          actualChunk <= Number(detection.limit)
        ) {
          showAlert(
            `本机检测为 ${detection.limit} 字，但本次在 ${actualChunk} 字内仍发生降级。` +
              "请减少自动分段字数后再生成；这次音频已按降级结果保留。",
            false,
            "检测值内仍发生降级"
          );
        } else {
          showAlert(
            data.take.degradedReason ||
              "当前设备性能不足，已自动把文本分段后生成；音频已保留。",
            false,
            "已自动降级生成"
          );
        }
      } else {
        toast("配音已生成，可以先试听");
      }
    } catch (error) {
      reportGenerationFailure(error, "dub", () => generate());
    } finally {
      state.generationId = null;
      state.cancelRequested = false;
      setBusy(false);
    }
  }

  // -------------------------------------------------------------- voice lab

  function currentMode() {
    return MODES.find((mode) => mode.id === state.mode) || MODES[0];
  }

  function renderModeSummary() {
    const mode = currentMode();
    for (const card of document.querySelectorAll(".mode-summary")) {
      card.classList.toggle("is-lab", mode.id === "lab");
      const name = card.querySelector(".mode-summary-name");
      const meta = card.querySelector(".mode-summary-meta");
      if (name) name.textContent = mode.name;
      if (meta) meta.textContent = mode.meta;
      card.setAttribute("aria-label", `当前模式：${mode.name}。打开工作模式切换`);
    }
  }

  function renderModePicker() {
    if (!els.modePicker) return;
    els.modePicker.innerHTML = MODES.map((mode) => {
      const active = mode.id === state.mode;
      return `
        <button class="mode-pick${active ? " is-active" : ""}" type="button" data-mode="${mode.id}"
          aria-current="${active ? "true" : "false"}">
          <span class="mode-pick-icon" aria-hidden="true">${MODE_ICONS[mode.id] || ""}</span>
          <span class="mode-pick-copy">
            <span class="mode-pick-kicker">${mode.kicker}</span>
            <strong>${mode.name}</strong>
            <span class="mode-pick-sub">${mode.sub}</span>
            <p>${mode.description}</p>
            <span class="mode-pick-tags">${mode.tags.map((tag) => `<i>${tag}</i>`).join("")}</span>
          </span>
          <span class="mode-pick-state">${active ? "当前模式" : "切换"}</span>
        </button>`;
    }).join("");
  }

  function openModePanel() {
    state.modePanelOpener = document.activeElement;
    renderModePicker();
    els.modeModal.hidden = false;
    requestAnimationFrame(() => els.modeModalClose.focus());
  }

  function closeModePanel() {
    if (!els.modeModal || els.modeModal.hidden) return;
    els.modeModal.hidden = true;
    const opener = state.modePanelOpener;
    state.modePanelOpener = null;
    if (opener && typeof opener.focus === "function") opener.focus();
  }

  function setMode(mode) {
    const next = MODES.find((item) => item.id === mode);
    if (!next) return;
    const changed = state.mode !== mode;
    state.mode = mode;
    const isLab = mode === "lab";
    els.voiceLab.hidden = !isLab;
    document.querySelectorAll(".dub-only").forEach((node) => {
      node.hidden = isLab;
    });
    renderModeSummary();
    if (!changed) return;
    if (isLab) {
      audio.pause();
      stopVoiceAudition();
      if (!state.designMeta) loadDesignMeta();
    } else {
      stopDesignAudio();
      if (state.voices.length) refreshVoiceCatalog();
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function loadDesignMeta() {
    try {
      const data = await api("/api/design/meta");
      state.designMeta = data;
      const model =
        (data.models || []).find((item) => item.id === data.defaultModelId) ||
        (data.models || [])[0];
      if (els.labModelSelect) {
        if (!els.labModelSelect.options.length) {
          for (const item of data.models || []) {
            const option = document.createElement("option");
            option.value = item.id;
            option.textContent = item.name || item.id;
            els.labModelSelect.appendChild(option);
          }
        }
        els.labModelSelect.value =
          (model && model.id) || data.defaultModelId || "";
      }
      if (!els.labText.value.trim() && data.defaultText) {
        els.labText.value = data.defaultText;
      }
      updateLabCounts();
      renderAdaptiveCopy();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function updateLabCounts() {
    const description = [...els.labDescription.value].length;
    const text = [...els.labText.value].length;
    els.labDescriptionCount.textContent = `${description} 字`;
    els.labTextCount.textContent = `${text} 字`;
    els.labDescriptionCount.classList.remove("warn");
    els.labTextCount.classList.remove("warn");
    updateLabGenerateState();
  }

  function updateLabGenerateState() {
    const description = els.labDescription.value.trim();
    const text = [...els.labText.value.trim()].length;
    const engineDown = state.engine && state.engine.state === "error";
    const ready = Boolean(description) && text >= 8 && !engineDown;
    els.labGenerateBtn.disabled = state.designBusy || !ready;
    els.labRegenerateBtn.disabled =
      state.designBusy || !state.designBatch || !ready;
    if (els.labCancelBtn) {
      els.labCancelBtn.hidden = !state.designBusy;
      els.labCancelBtn.disabled = false;
    }
  }

  function setDesignBusy(busy) {
    state.designBusy = busy;
    if (busy) state.designCancelRequested = false;
    els.labGenerateBtn.classList.toggle("loading", busy);
    if (els.labGenerateLabel) {
      els.labGenerateLabel.textContent = busy ? "正在生成三个候选…" : "生成音色";
    }
    els.labGenerateBtn.disabled = busy;
    if (els.labCancelBtn) {
      els.labCancelBtn.hidden = !busy;
      els.labCancelBtn.disabled = false;
      const label = els.labCancelBtn.querySelector("span");
      if (label) label.textContent = "取消";
    }
    updateLabGenerateState();
  }

  async function generateDesign() {
    if (state.designBusy) return;
    const autoRetry = Boolean(state.autoRetryNext);
    state.autoRetryNext = false;
    if (!autoRetry) state.performanceAutoRetryUsed = false;
    const description = els.labDescription.value.trim();
    const text = els.labText.value.trim();
    const meta = state.designMeta;
    if (!description) {
      toast("先写下你想要的音色描述", true);
      els.labDescription.focus();
      return;
    }
    const textLength = [...text].length;
    if (textLength < (meta?.limits?.textMin || 8)) {
      toast("试听台词太短，至少写 8 个字", true);
      els.labText.focus();
      return;
    }
    if (state.engine && state.engine.state === "error") {
      toast("引擎尚未就绪，请先点右上角重试", true);
      return;
    }
    const rawSeed = els.labSeed.value.trim();
    const seed = rawSeed ? Number(rawSeed) : undefined;
    if (rawSeed && (!Number.isInteger(seed) || seed < 1 || seed > 2147483647)) {
      toast("seed 必须是 1–2147483647 的整数", true);
      els.labSeed.focus();
      return;
    }
    const generationId = newGenerationId();
    state.designGenerationId = generationId;
    setDesignBusy(true);
    stopDesignAudio();
    try {
      const data = await api("/api/design/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          generationId,
          description,
          text,
          count: meta?.count || 3,
          seed,
          modelId: (els.labModelSelect && els.labModelSelect.value) ||
            meta?.defaultModelId,
          guidanceScale: meta?.guidanceScale || 4.0,
          temperature: 0.9,
          topK: 50,
        }),
      });
      state.designSaved.clear();
      renderDesignCandidates(data.batch || {}, data.candidates || []);
      els.labOutputHint.textContent =
        "候选人声已生成。试听并挑一个保存，保存后会进入配音页的音色库。";
      if (data.batch && data.batch.degraded) {
        showAlert(
          data.batch.degradedReason ||
            "当前设备性能不足，试听台词已自动分段生成；候选音频已保留。",
          false,
          "已自动降级生成"
        );
      } else {
        toast("三个候选已生成，先试听再保存");
      }
    } catch (error) {
      reportGenerationFailure(error, "design", () => generateDesign());
    } finally {
      state.designGenerationId = null;
      state.designCancelRequested = false;
      setDesignBusy(false);
    }
  }

  function renderDesignCandidates(batch, candidates) {
    state.designBatch = batch;
    state.designCandidates = candidates;
    els.labEmpty.hidden = true;
    els.labCandidates.hidden = false;
    els.labOutputActions.hidden = false;
    els.labBatchTag.textContent = batch.batchId
      ? `BATCH ${String(batch.batchId).slice(-5).toUpperCase()}`
      : "BATCH —";
    els.labCandidates.innerHTML = "";
    for (const candidate of candidates) {
      const saved = state.designSaved.get(candidate.index);
      const peaks =
        Array.isArray(candidate.peaks) && candidate.peaks.length
          ? candidate.peaks
          : Array.from({ length: 30 }, (_, i) => {
              const seed = Number(candidate.seed) || 1;
              return 0.18 + ((seed * (i + 3) * 17) % 80) / 100;
            });
      const bars = peaks
        .slice(0, 32)
        .map((value, barIndex) => {
          const height = Math.max(3, Math.round(Number(value) * 30));
          return `<span style="height:${height}px;--i:${barIndex}"></span>`;
        })
        .join("");
      const card = document.createElement("article");
      card.className = `lab-card${saved ? " is-saved" : ""}`;
      card.dataset.index = String(candidate.index);
      card.style.setProperty("--i", String(candidate.index - 1));
      card.innerHTML = `
        <div class="lab-card-head">
          <div class="lab-card-title">
            <span class="lab-card-index">0${candidate.index}</span>
            <span>候选 ${String(candidate.index).padStart(2, "0")}</span>
          </div>
          <span class="lab-card-seed">seed ${escapeHtml(String(candidate.seed ?? "—"))}</span>
        </div>
        <div class="lab-card-wave" aria-hidden="true">${bars}</div>
        <div class="lab-card-meta">
          <span>${formatTime(candidate.duration)}</span>
          <span>耗时 ${candidate.elapsed ?? "—"} s</span>
        </div>
        <div class="lab-card-actions">
          <button class="btn btn-quiet lab-play" type="button" data-action="play" data-index="${candidate.index}">
            <svg class="icon-play" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>
            <svg class="icon-pause" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5h4v14H7zm6 0h4v14h-4z"/></svg>
            <span class="lab-play-label">试听</span>
          </button>
          ${
            saved
              ? `<span class="lab-saved-hint">已保存 · ${escapeHtml(saved.name || "")}</span>
                 <button class="btn btn-quiet" type="button" data-action="pack" data-voice-id="${escapeHtml(saved.id)}">
                   <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16v13H4zM4 7l2-3h12l2 3M9 12h6"/></svg>
                   下载音色包
                 </button>`
              : `<button class="btn btn-primary" type="button" data-action="save" data-index="${candidate.index}">
                   <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h11l3 3v13H5zM8 4v6h8V4M8 20v-6h8v6"/></svg>
                   保存为音色
                 </button>`
          }
          <button class="btn btn-ghost" type="button" data-action="download" data-index="${candidate.index}">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v3h16v-3"/></svg>
            下载 WAV
          </button>
        </div>`;
      card.querySelector('[data-action="play"]').addEventListener("click", () => {
        playDesignCandidate(candidate.index);
      });
      const saveButton = card.querySelector('[data-action="save"]');
      if (saveButton) {
        saveButton.addEventListener("click", () => openSaveVoice(candidate.index));
      }
      const packButton = card.querySelector('[data-action="pack"]');
      if (packButton) {
        packButton.addEventListener("click", () => downloadVoicePack(saved.id));
      }
      card.querySelector('[data-action="download"]').addEventListener("click", () => {
        downloadDesignCandidate(candidate.index);
      });
      els.labCandidates.appendChild(card);
    }
  }

  function updateDesignPlayButtons() {
    for (const button of els.labCandidates.querySelectorAll('[data-action="play"]')) {
      const index = Number(button.dataset.index);
      const label = button.querySelector(".lab-play-label");
      if (label) label.textContent = index === state.designPlayingIndex ? "停止" : "试听";
      button.classList.toggle("playing", index === state.designPlayingIndex);
    }
  }

  function stopDesignAudio() {
    if (state.designAudio) {
      state.designAudio.pause();
      state.designAudio = null;
    }
    state.designPlayingIndex = null;
    updateDesignPlayButtons();
  }

  function playDesignCandidate(index) {
    if (state.designPlayingIndex === index) {
      stopDesignAudio();
      return;
    }
    stopDesignAudio();
    const candidate = state.designCandidates.find((item) => item.index === index);
    if (!candidate || !candidate.audioUrl) return;
    const player = new Audio(candidate.audioUrl);
    state.designAudio = player;
    state.designPlayingIndex = index;
    updateDesignPlayButtons();
    player.addEventListener("ended", () => {
      if (state.designAudio !== player) return;
      stopDesignAudio();
    });
    player.addEventListener("error", () => {
      if (state.designAudio === player) stopDesignAudio();
      toast("候选音频加载失败，请重新生成", true);
    });
    player.play().catch(() => {
      if (state.designAudio === player) stopDesignAudio();
      toast("候选音频播放失败", true);
    });
  }

  async function downloadDesignCandidate(index) {
    const candidate = state.designCandidates.find((item) => item.index === index);
    const batch = state.designBatch;
    if (!candidate || !batch) return;
    const bridge = window.pywebview && window.pywebview.api;
    if (bridge && bridge.save_design_candidate) {
      try {
        const result = await bridge.save_design_candidate(batch.batchId, index);
        if (!result || result.cancelled) return;
        if (result.ok) toast(`候选 0${index} 已导出`);
        else toast(result.error || "导出失败", true);
      } catch (error) {
        toast(error.message || "导出失败", true);
      }
      return;
    }
    const link = document.createElement("a");
    link.href = candidate.audioUrl;
    link.download = `design-${batch.batchId}-${index}.wav`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  async function downloadVoicePack(voiceId) {
    const voice = voiceById(voiceId);
    if (!voice) return;
    const bridge = window.pywebview && window.pywebview.api;
    if (bridge && bridge.save_voice_pack) {
      try {
        const result = await bridge.save_voice_pack(voiceId);
        if (!result || result.cancelled) return;
        if (result.ok) toast(`音色包已导出：${voice.name || voice.id}`);
        else toast(result.error || "导出音色包失败", true);
      } catch (error) {
        toast(error.message || "导出音色包失败", true);
      }
      return;
    }
    const link = document.createElement("a");
    link.href = `/api/voices/${encodeURIComponent(voiceId)}/pack.zip`;
    link.download = `${voiceId}.zip`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function openSaveVoice(index) {
    const candidate = state.designCandidates.find((item) => item.index === index);
    if (!candidate || !state.designBatch) return;
    state.pendingDesignIndex = index;
    els.saveVoiceSub.textContent = `候选 0${index} · seed ${candidate.seed}`;
    const suffix = String(state.designBatch.batchId || "").slice(-4).toUpperCase();
    els.saveVoiceName.value = `音色 ${suffix || "NEW"}`;
    els.saveVoiceNote.value = "";
    els.saveVoiceModal.hidden = false;
    els.saveVoiceName.focus();
    els.saveVoiceName.select();
  }

  function closeSaveVoice() {
    els.saveVoiceModal.hidden = true;
    state.pendingDesignIndex = null;
  }

  async function saveDesignVoice() {
    const index = state.pendingDesignIndex;
    const batch = state.designBatch;
    if (!batch || !index) return;
    const name = els.saveVoiceName.value.trim();
    if (!name) {
      toast("先给这把音色起个名字", true);
      els.saveVoiceName.focus();
      return;
    }
    const candidate = state.designCandidates.find((item) => item.index === index);
    els.saveVoiceConfirm.disabled = true;
    els.saveVoiceConfirm.textContent = "保存中…";
    try {
      const data = await api("/api/design/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          batchId: batch.batchId,
          index,
          name,
          note: els.saveVoiceNote.value.trim(),
        }),
      });
      state.voices = data.voices || state.voices;
      const voice = data.voice;
      state.designSaved.set(index, voice || { id: "", name });
      closeSaveVoice();
      renderDesignCandidates(state.designBatch, state.designCandidates);
      els.labOutputHint.textContent = `已保存「${voice?.name || name}」到音色库，可下载音色包或去配音页使用。`;
      await refreshVoiceCatalog();
      toast(`已保存到音色库：${voice?.name || name}`);
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.saveVoiceConfirm.disabled = false;
      els.saveVoiceConfirm.textContent = "保存到音色库";
    }
  }

  async function refreshVoiceCatalog() {
    try {
      const data = await api("/api/voices");
      state.voices = data.voices || [];
      if (isNoReferenceSelected()) {
        renderVoiceSelect();
        return;
      }
      const current = voiceById(state.selectedVoiceId);
      if (current) {
        applyVoice(current);
      } else {
        const fallback =
          state.voices.find((voice) => voice.id === data.default) ||
          state.voices[0];
        if (fallback) applyVoice(fallback);
      }
    } catch (error) {
      console.warn(error);
    }
  }

  // ------------------------------------------------------------------- take

  function renderTake(take, fresh = false) {
    state.currentTake = take;
    state.progress = 0;
    els.previewEmpty.hidden = true;
    els.previewContent.hidden = false;
    els.takeTag.textContent = `TAKE ${String(take.id).slice(-6).toUpperCase()}`;
    els.metaDuration.textContent = formatTime(take.duration);
    els.metaChunks.textContent = `${take.chunkCount || 1} 段`;
    els.metaElapsed.textContent = `${take.elapsed ?? "—"} s`;
    els.metaSeed.textContent = take.seed ?? "—";
    if (fresh) state.lastSeed = take.seed;
    applyAudioSettings(take);
    els.previewEmotion.textContent = take.emotion
      ? `情绪：${take.emotion}`
      : take.noReference
        ? "情绪：使用随机音色描述"
        : "情绪：使用音色基础语气";
    els.previewText.textContent = take.text || "";
    els.previewVoice.textContent = `音色：${take.voiceName || state.voice?.name || "—"}`;
    els.exportHint.textContent = "";
    renderSavedState(take);
    updateGenerateState();

    audio.pause();
    audio.src = take.audioUrl;
    audio.load();
    els.playBtn.classList.remove("playing");
    els.timeLabel.textContent = `0:00 / ${formatTime(take.duration)}`;
    els.waveProgress.style.opacity = "0";
    window.requestAnimationFrame(() => drawWave(take.peaks || [], 0));
    if (fresh) {
      els.previewContent.animate(
        [
          { opacity: 0, transform: "translateY(6px)" },
          { opacity: 1, transform: "translateY(0)" },
        ],
        { duration: 320, easing: "ease-out" }
      );
    }
  }

  function renderSavedState(take) {
    const saved = Boolean(take.saved);
    els.saveBtn.classList.toggle("saved", saved);
    els.saveBtn.innerHTML = saved
      ? '<svg viewBox="0 0 24 24"><path d="M5 12l4 4L19 6"/></svg> 已保存'
      : '<svg viewBox="0 0 24 24"><path d="M5 4h11l3 3v13H5zM8 4v6h8V4M8 20v-6h8v6"/></svg> 保存到作品';
  }

  async function toggleSave() {
    const take = state.currentTake;
    if (!take || state.busy) return;
    els.saveBtn.disabled = true;
    try {
      const data = await api(`/api/takes/${take.id}/save`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ saved: !take.saved }),
      });
      if (data.deleted) {
        clearPreview();
        await loadLibrary();
        toast("已取消保存；这条生成已超过 15 条上限，被自动清理", true);
        return;
      }
      state.currentTake = data.take;
      renderSavedState(data.take);
      await loadLibrary();
      toast(data.take.saved ? "已保存到作品" : "已取消保存");
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.saveBtn.disabled = false;
    }
  }

  async function exportTake(take = state.currentTake) {
    if (!take) return;
    const defaultName = `配音_${take.id}.wav`;
    els.exportBtn.disabled = true;
    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.export_take) {
        const result = await window.pywebview.api.export_take(take.id);
        if (result && result.ok) {
          els.exportHint.textContent = `已导出：${result.path}`;
          toast("WAV 已导出");
        } else if (result && result.cancelled) {
          els.exportHint.textContent = "";
        } else {
          throw new Error((result && result.error) || "导出失败");
        }
      } else {
        const link = document.createElement("a");
        link.href = take.audioUrl;
        link.download = defaultName;
        document.body.appendChild(link);
        link.click();
        link.remove();
        els.exportHint.textContent = "已交给浏览器下载";
        toast("WAV 已开始下载");
      }
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.exportBtn.disabled = false;
    }
  }

  // -------------------------------------------------------------------- audio

  function drawWave(peaks, progress) {
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const bars = peaks.length || 48;
    const gap = 3;
    const barWidth = Math.max(1.5, (width - gap * (bars - 1)) / bars);
    const center = height / 2;
    const playedUntil = width * Math.max(0, Math.min(1, progress));

    for (let index = 0; index < bars; index += 1) {
      const raw = peaks.length ? peaks[index] : 0.2 + 0.6 * Math.abs(Math.sin(index * 1.7));
      const amplitude = Math.max(0.08, raw) * (height * 0.43);
      const x = index * (barWidth + gap);
      const played = x <= playedUntil;
      ctx.fillStyle = played ? "rgba(243, 195, 141, 0.95)" : "rgba(232, 164, 92, 0.26)";
      const radius = Math.min(barWidth / 2, 2);
      roundRect(ctx, x, center - amplitude, barWidth, amplitude * 2, radius);
      ctx.fill();
    }
    els.waveProgress.style.left = `${Math.min(100, progress * 100)}%`;
  }

  function roundRect(context, x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    context.beginPath();
    context.moveTo(x + r, y);
    context.arcTo(x + width, y, x + width, y + height, r);
    context.arcTo(x + width, y + height, x, y + height, r);
    context.arcTo(x, y + height, x, y, r);
    context.arcTo(x, y, x + width, y, r);
    context.closePath();
  }

  function refreshProgress() {
    if (!state.currentTake) return;
    const duration = Number.isFinite(audio.duration) ? audio.duration : state.currentTake.duration;
    const progress = duration > 0 ? audio.currentTime / duration : 0;
    state.progress = progress;
    drawWave(state.currentTake.peaks || [], progress);
    els.waveProgress.style.opacity = progress > 0 ? "1" : "0";
    els.timeLabel.textContent = `${formatTime(audio.currentTime)} / ${formatTime(duration)}`;
  }

  async function togglePlay() {
    if (!state.currentTake) return;
    if (audio.paused) {
      try {
        await audio.play();
      } catch (error) {
        toast("无法播放这条音频", true);
      }
    } else {
      audio.pause();
    }
  }

  // ------------------------------------------------------------------ library

  async function loadLibrary() {
    try {
      const data = await api("/api/library");
      state.library = {
        recent: data.recent || [],
        saved: data.saved || [],
      };
      renderShelves();
    } catch (error) {
      // Keep the main flow usable even if the shelves are temporarily unavailable.
      console.warn(error);
    }
  }

  function renderShelves() {
    const { recent, saved } = state.library;
    els.recentCount.textContent = `${recent.length} / 15`;
    els.savedCount.textContent = saved.length;
    renderShelf(
      els.historyList,
      recent,
      "生成第一条配音后，这里会留下最近 15 条记录。"
    );
    renderShelf(
      els.savedList,
      saved,
      "点“保存到作品”，把满意的配音收进这里。"
    );
  }

  function renderShelf(container, takes, emptyText) {
    if (!takes.length) {
      container.innerHTML = `<p class="history-empty">${emptyText}</p>`;
      return;
    }
    container.innerHTML = "";
    for (const take of takes) {
      const row = document.createElement("div");
      row.className = "history-row";
      row.innerHTML = `
        <button class="history-play" type="button" title="试听" aria-label="试听">
          <svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>
        </button>
        <div class="history-main">
          <span class="history-text"></span>
          <span class="history-sub"><span class="emotion"></span><span>${formatTime(take.duration)}</span><span>${escapeHtml(take.voiceName || "")}</span></span>
        </div>
        <div class="history-side">
          ${take.saved ? '<span class="badge saved">已保存</span>' : ""}
          <button class="icon-btn" type="button" title="导出 WAV" aria-label="导出 WAV">
            <svg viewBox="0 0 24 24"><path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v3h16v-3"/></svg>
          </button>
        </div>`;
      row.querySelector(".history-text").textContent = take.text || "";
      row.querySelector(".emotion").textContent = take.emotion || "基础语气";
      row.addEventListener("click", () => loadTake(take));
      row.querySelector(".history-play").addEventListener("click", (event) => {
        event.stopPropagation();
        loadTake(take, true);
      });
      row.querySelector(".icon-btn").addEventListener("click", (event) => {
        event.stopPropagation();
        exportTake(take);
      });
      container.appendChild(row);
    }
  }

  function loadTake(take, autoplay = false) {
    if (state.busy) {
      toast("正在生成，稍后再切换这条配音", true);
      return;
    }
    if (take.noReference) {
      selectVoice(NO_REFERENCE_VOICE_ID, false, false);
    } else if (take.voiceId && voiceById(take.voiceId)) {
      selectVoice(take.voiceId, false, false);
    }
    renderTake(take);
    els.emotion.value = take.emotion || "";
    els.text.value = take.text || "";
    updateCounts();
    toast("已载入这条配音，可修改情绪或台词后重新生成");
    if (autoplay) {
      window.setTimeout(togglePlay, 80);
    }
  }

  function clearPreview() {
    state.currentTake = null;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    els.previewContent.hidden = true;
    els.previewEmpty.hidden = false;
    els.seedStar.disabled = true;
    els.seedStar.textContent = "☆";
    els.seedStar.classList.remove("active");
    updateGenerateState();
  }

  function resetDubEditor() {
    if (state.busy) {
      toast("正在生成，稍后再清空", true);
      return;
    }
    els.emotion.value = "";
    els.text.value = "";
    setSeed(null);
    els.guidanceInput.value = "3";
    els.temperatureInput.value = "0.9";
    els.topKInput.value = "50";
    els.gapInput.value = "400";
    els.autoChunkToggle.checked = false;
    els.chunkCharsInput.value = "";
    if (els.advancedSettings) els.advancedSettings.open = false;
    clearPreview();
    renderChunkControls();
    updateCounts();
    els.emotion.focus();
    toast("已清空提示词、原句和设置，保留当前音色与模型");
  }

  function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = value;
    return div.innerHTML;
  }

  // --------------------------------------------------------------------- init

  els.emotion.addEventListener("input", updateCounts);
  els.text.addEventListener("input", updateCounts);
  els.generateBtn.addEventListener("click", generate);
  if (els.cancelGenerateBtn) {
    els.cancelGenerateBtn.addEventListener("click", () => cancelGeneration("dub"));
  }
  if (els.alertClose) els.alertClose.addEventListener("click", dismissAlert);
  if (els.alertConfirm) els.alertConfirm.addEventListener("click", confirmAlert);
  if (els.alertOk) {
    els.alertOk.addEventListener("click", () => {
      if (state.alertOnCancel) dismissAlert();
      else closeAlert();
    });
  }
  if (els.alertReminder) {
    els.alertReminder.addEventListener("change", () => {
      setPerformanceNoticeMode(els.alertReminder.value);
    });
  }
  if (els.alertModal) {
    els.alertModal.addEventListener("click", (event) => {
      if (event.target === els.alertModal) dismissAlert();
    });
  }
  if (els.clearBtn) els.clearBtn.addEventListener("click", resetDubEditor);
  els.regenBtn.addEventListener("click", generate);
  els.saveBtn.addEventListener("click", toggleSave);
  els.exportBtn.addEventListener("click", () => exportTake());
  els.playBtn.addEventListener("click", togglePlay);
  els.retryBtn.addEventListener("click", retryEngine);
  els.enginePill.addEventListener("click", () => {
    if (state.engine && state.engine.state === "error") retryEngine();
  });
  els.refreshBtn.addEventListener("click", loadLibrary);
  els.voiceSettingsBtn.addEventListener("click", openVoiceModal);
  els.voiceSelect.addEventListener("change", () => {
    selectVoice(els.voiceSelect.value);
  });
  els.voiceAuditionBtn.addEventListener("click", toggleVoiceAudition);
  els.voiceClose.addEventListener("click", closeVoiceModal);
  els.voiceModal.addEventListener("click", (event) => {
    if (event.target === els.voiceModal) closeVoiceModal();
  });
  els.importFolderBtn.addEventListener("click", () => importVoice("folder"));
  els.importFileBtn.addEventListener("click", () => importVoice("file"));

  els.modelSettingsBtn.addEventListener("click", openModelModal);
  if (els.labModelSettingsBtn) {
    els.labModelSettingsBtn.addEventListener("click", openModelModal);
  }
  els.modelModalClose.addEventListener("click", closeModelModal);
  els.modelModal.addEventListener("click", (event) => {
    if (event.target === els.modelModal) closeModelModal();
  });
  els.modelImportBtn.addEventListener("click", scanModelFolder);
  els.modelImportGgufBtn.addEventListener("click", pickGgufFile);
  els.envInstallConfirm.addEventListener("click", () => {
    if (state.envJobId && els.envInstallCancel.textContent === "关闭") {
      closeEnvInstall();
      return;
    }
    startEnvironmentInstall();
  });
  els.envInstallCancel.addEventListener("click", () => closeEnvInstall());
  els.envInstallClose.addEventListener("click", () => closeEnvInstall());
  els.envInstallModal.addEventListener("click", (event) => {
    if (event.target === els.envInstallModal) closeEnvInstall();
  });
  els.modelCandidateClose.addEventListener("click", closeModelCandidateModal);
  els.modelCandidateCancel.addEventListener("click", closeModelCandidateModal);
  els.modelCandidateModal.addEventListener("click", (event) => {
    if (event.target === els.modelCandidateModal) closeModelCandidateModal();
  });
  els.modelCandidateConfirm.addEventListener("click", () => {
    const keys = [
      ...els.modelCandidateList.querySelectorAll(
        'input[type="checkbox"]:checked'
      ),
    ].map((input) => input.value);
    if (keys.length) importModelKeys(keys);
  });

  els.modelSelect.addEventListener("change", () => {
    renderChunkControls();
    renderVoiceSelect();
    updateCounts();
    updateLabCounts();
  });
  if (els.labModelSelect) {
    els.labModelSelect.addEventListener("change", () => {
      renderChunkControls();
      updateLabCounts();
    });
  }
  els.autoChunkToggle.addEventListener("change", () => {
    if (els.autoChunkToggle.checked && !els.chunkCharsInput.value) {
      const detection = currentDetection();
      if (detection) els.chunkCharsInput.value = String(detection.limit);
    }
    renderChunkControls();
    updateCounts();
  });
  if (els.detectLimitBtn) {
    els.detectLimitBtn.addEventListener("click", async () => {
      if (!autoChunkEnabled()) {
        toast("先打开自动分段，再执行本机检测", true);
        return;
      }
      const modelId = currentModelId();
      if (!modelId) {
        toast("请先选择模型", true);
        return;
      }
      await ensureDetectionForModel(modelId, true, true);
    });
  }
  els.chunkCharsInput.addEventListener("input", () => {
    const detection = currentDetection();
    const value = Number(els.chunkCharsInput.value);
    if (detection && Number.isFinite(value) && value > detection.limit) {
      els.chunkCharsInput.value = String(detection.limit);
    }
    renderChunkControls();
    updateCounts();
  });

  document.querySelectorAll("[data-open-mode-panel]").forEach((button) => {
    button.addEventListener("click", openModePanel);
  });
  els.modeModalClose.addEventListener("click", closeModePanel);
  els.modeModal.addEventListener("click", (event) => {
    if (event.target === els.modeModal) closeModePanel();
  });
  els.modePicker.addEventListener("click", (event) => {
    const button = event.target.closest("[data-mode]");
    if (!button) return;
    const next = MODES.find((mode) => mode.id === button.dataset.mode);
    const changed = state.mode !== button.dataset.mode;
    setMode(button.dataset.mode);
    closeModePanel();
    if (changed && next) toast(`已切换到${next.name}`);
  });
  els.labDescription.addEventListener("input", updateLabCounts);
  els.labText.addEventListener("input", updateLabCounts);
  els.labDefaultTextBtn.addEventListener("click", () => {
    els.labText.value =
      state.designMeta?.defaultText ||
      "今天的风很轻，窗外的树叶慢慢晃动，一切都显得安静而从容。";
    updateLabCounts();
    els.labText.focus();
  });
  els.labSeedRandomBtn.addEventListener("click", () => {
    els.labSeed.value = "";
    updateLabCounts();
    toast("已改为随机 seed");
  });
  els.labGenerateBtn.addEventListener("click", generateDesign);
  els.labRegenerateBtn.addEventListener("click", generateDesign);
  if (els.labCancelBtn) {
    els.labCancelBtn.addEventListener("click", () => cancelGeneration("design"));
  }
  els.labDescription.parentElement
    .querySelector(".lab-presets")
    .addEventListener("click", (event) => {
      const button = event.target.closest("button[data-lab-preset]");
      if (!button) return;
      const preset = button.dataset.labPreset;
      const current = els.labDescription.value.trim();
      const next = current ? `${current}，${preset}` : preset;
      els.labDescription.value = next;
      updateLabCounts();
      els.labDescription.focus();
    });
  els.saveVoiceClose.addEventListener("click", closeSaveVoice);
  els.saveVoiceCancel.addEventListener("click", closeSaveVoice);
  els.saveVoiceModal.addEventListener("click", (event) => {
    if (event.target === els.saveVoiceModal) closeSaveVoice();
  });
  els.saveVoiceConfirm.addEventListener("click", saveDesignVoice);
  els.saveVoiceName.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveDesignVoice();
    }
  });

  els.seedRandomBtn.addEventListener("click", () => {
    setSeed(null);
    toast("已改为随机 seed（留空）");
    els.seedInput.focus();
  });
  els.seedLastBtn.addEventListener("click", () => {
    if (!state.lastSeed) {
      toast("还没有可沿用的 seed，先生成一条配音", true);
      return;
    }
    setSeed(state.lastSeed);
    toast(`已沿用上次 seed：${state.lastSeed}`);
  });
  els.seedFavoriteSelect.addEventListener("change", () => {
    const value = els.seedFavoriteSelect.value;
    if (!value) return;
    setSeed(value, false);
    toast(`已填入收藏 seed：${value}`);
  });
  els.seedStar.addEventListener("click", openSeedFavorite);
  els.seedModalClose.addEventListener("click", closeSeedModal);
  els.seedModal.addEventListener("click", (event) => {
    if (event.target === els.seedModal) closeSeedModal();
  });
  els.seedFavSave.addEventListener("click", saveSeedFavorite);
  els.seedFavRemove.addEventListener("click", removeSeedFavorite);
  els.seedNoteInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveSeedFavorite();
    }
  });

  els.quickRow.addEventListener("click", (event) => {    const button = event.target.closest("button[data-emotion]");
    if (!button) return;
    els.emotion.value = button.dataset.emotion;
    updateCounts();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && els.alertModal && !els.alertModal.hidden) {
      dismissAlert();
      return;
    }
    if (event.key === "Escape" && !els.modelCandidateModal.hidden) {
      closeModelCandidateModal();
      return;
    }
    if (event.key === "Escape" && !els.envInstallModal.hidden) {
      closeEnvInstall();
      return;
    }
    if (event.key === "Escape" && !els.modelModal.hidden) {
      closeModelModal();
      return;
    }
    if (event.key === "Escape" && !els.modeModal.hidden) {
      closeModePanel();
      return;
    }
    if (event.key === "Escape" && !els.saveVoiceModal.hidden) {
      closeSaveVoice();
      return;
    }
    if (event.key === "Escape" && !els.seedModal.hidden) {
      closeSeedModal();
      return;
    }
    if (event.key === "Escape" && !els.voiceModal.hidden) {
      closeVoiceModal();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      generate();
    }
  });

  audio.addEventListener("loadedmetadata", () => {
    if (!state.currentTake) return;
    const duration = Number.isFinite(audio.duration)
      ? audio.duration
      : state.currentTake.duration;
    els.timeLabel.textContent = `0:00 / ${formatTime(duration)}`;
  });
  audio.addEventListener("timeupdate", refreshProgress);
  audio.addEventListener("play", () => {
    els.playBtn.classList.add("playing");
  });
  audio.addEventListener("pause", () => {
    els.playBtn.classList.remove("playing");
  });
  audio.addEventListener("ended", () => {
    els.playBtn.classList.remove("playing");
    refreshProgress();
  });
  audio.addEventListener("error", () => {
    if (state.currentTake) toast("音频加载失败，请重新生成", true);
  });

  window.addEventListener("resize", () => {
    if (state.currentTake) drawWave(state.currentTake.peaks || [], state.progress);
  });

  renderModeSummary();
  els.autoChunkToggle.checked = false;
  updateCounts();
  updateLabCounts();
  els.seedStar.disabled = true;
  loadModels();
  loadEnvironments();
  loadSeedFavorites();
  loadDesignMeta();
  loadVoices();
  loadStatus();
  loadLibrary();
})();
