/* First-run setup wizard.
 *
 * Standalone on purpose: this file must not call helpers inside app.js, so a
 * broken main script can never trap the user inside an unusable setup modal.
 * Every request handles its own errors and reports them inside #setupStatus.
 */
(() => {
  "use strict";

  const STATUS_URL = "/api/setup/status";
  const SCAN_URL = "/api/setup/scan";
  const MODEL_INSTALL_URL = "/api/setup/models/install";
  const ENV_INSTALL_URL = "/api/setup/environments/install";
  const JOB_URL = "/api/setup/jobs/";
  const REMINDER_URL = "/api/setup/reminder";
  const COMPLETE_URL = "/api/setup/complete";
  const ENGINE_URL = "/api/status";
  const POLL_MS = 700;

  const els = {
    modal: document.getElementById("setupModal"),
    close: document.getElementById("setupClose"),
    modelList: document.getElementById("setupModelList"),
    modelBadge: document.getElementById("setupModelBadge"),
    modelEmpty: document.getElementById("setupModelEmpty"),
    modelPath: document.getElementById("setupModelPath"),
    modelFolder: document.getElementById("setupModelFolderBtn"),
    modelInstall: document.getElementById("setupModelInstallBtn"),
    openLibrary: document.getElementById("setupOpenLibraryBtn"),
    envList: document.getElementById("setupEnvList"),
    envBadge: document.getElementById("setupEnvBadge"),
    envHint: document.getElementById("setupEnvHint"),
    envEmpty: document.getElementById("setupEnvEmpty"),
    envPath: document.getElementById("setupEnvPath"),
    envFolder: document.getElementById("setupEnvFolderBtn"),
    envInstall: document.getElementById("setupEnvInstallBtn"),
    status: document.getElementById("setupStatus"),
    progress: document.getElementById("setupProgress"),
    progressBar: document.getElementById("setupProgressBar"),
    progressText: document.getElementById("setupProgressText"),
    install: document.getElementById("setupInstallBtn"),
    later: document.getElementById("setupLaterBtn"),
    remind: document.getElementById("setupRemindSelect"),
    rescan: document.getElementById("setupRescanBtn"),
    resetScan: document.getElementById("setupResetScanBtn"),
    boot: document.getElementById("setupBoot"),
    bootText: document.getElementById("setupBootText"),
    open: document.getElementById("setupOpenBtn"),
    modelModal: document.getElementById("modelModal"),
  };

  if (!els.modal || !els.modelList || !els.envList) return;

  const state = {
    status: null,
    busy: false,
    jobKind: "",
    promptSuppressed: false,
    lastFocus: null,
    selectedModelId: "",
    selectedCandidateId: "",
    selectedBundleId: "",
    selectedPackId: "",
  };

  // ------------------------------------------------------------------ helpers

  function sleep(ms) {
    return new Promise((resolve) => window.setTimeout(resolve, ms));
  }

  function text(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function labelOf(item, fallback) {
    if (!item) return fallback || "";
    return (
      item.label ||
      item.name ||
      item.descriptor ||
      item.title ||
      item.id ||
      fallback ||
      ""
    );
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(2)} GB`;
    if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MB`;
    if (value >= 1024) return `${Math.round(value / 1024)} KB`;
    return `${value} B`;
  }

  function setStatus(message, isError) {
    if (!els.status) return;
    els.status.textContent = message || "";
    els.status.classList.toggle("is-error", Boolean(isError));
  }

  function setBadge(element, message, mode) {
    if (!element) return;
    element.textContent = message;
    element.classList.toggle("is-ready", mode === "ready");
    element.classList.toggle("is-busy", mode === "busy");
  }

  function setProgress(percent, message) {
    const value = Math.max(0, Math.min(100, Number(percent) || 0));
    if (els.progress) {
      els.progress.hidden = false;
      els.progress.setAttribute("aria-valuenow", String(Math.round(value)));
    }
    if (els.progressBar) els.progressBar.style.width = `${value}%`;
    if (els.progressText) {
      els.progressText.hidden = false;
      els.progressText.textContent = message || `正在处理… ${Math.round(value)}%`;
    }
  }

  function hideProgress() {
    if (els.progress) {
      els.progress.hidden = true;
      els.progress.setAttribute("aria-valuenow", "0");
    }
    if (els.progressBar) els.progressBar.style.width = "0%";
    if (els.progressText) {
      els.progressText.hidden = true;
      els.progressText.textContent = "";
    }
  }

  function showBoot(message, isError) {
    if (!els.boot || !els.bootText) return;
    els.boot.hidden = false;
    els.bootText.textContent = message;
    els.bootText.classList.toggle("is-error", Boolean(isError));
  }

  async function request(path, options) {
    let response;
    try {
      response = await window.fetch(path, options);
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
      const message = (data && data.error) || `请求失败（HTTP ${response.status}）`;
      throw new Error(message);
    }
    return data || {};
  }

  function postJson(path, body) {
    return request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  function guard(promise) {
    if (promise && typeof promise.catch === "function") {
      promise.catch((error) => setStatus(error.message || "操作失败", true));
    }
  }

  // ---------------------------------------------------------------- rendering

  function makeCard(options) {
    const card = document.createElement("label");
    card.className = "setup-card";
    if (options.selected) card.classList.add("is-selected");
    if (options.disabled) card.classList.add("is-disabled");
    if (options.static) card.classList.add("is-static");

    let input = null;
    if (!options.static) {
      input = document.createElement("input");
      input.type = "radio";
      input.name = options.name;
      input.value = options.value;
      input.checked = Boolean(options.selected);
      input.disabled = Boolean(options.disabled);
      input.dataset.baseDisabled = options.disabled ? "1" : "0";
      if (options.bundleId !== undefined) input.dataset.bundleId = options.bundleId;
      if (options.packId !== undefined) input.dataset.packId = options.packId;
      input.addEventListener("change", () => {
        if (!input.checked) return;
        options.onSelect();
        markSelected(input);
        updateControls();
      });
      card.appendChild(input);
    }

    const main = text("span", "setup-card-main");
    main.appendChild(text("strong", "", options.title));
    if (options.meta) main.appendChild(text("span", "", options.meta));
    if (options.note) {
      main.appendChild(
        text(
          "span",
          `setup-card-note${options.noteOk ? " is-ok" : ""}`,
          options.note
        )
      );
    }
    card.appendChild(main);
    return card;
  }

  function markSelected(input) {
    els.modal
      .querySelectorAll(`input[type="radio"][name="${input.name}"]`)
      .forEach((radio) => {
        const card = radio.closest(".setup-card");
        if (!card) return;
        card.classList.toggle("is-selected", radio.checked);
      });
  }

  function applyBusyRadios() {
    els.modal.querySelectorAll('input[type="radio"]').forEach((input) => {
      input.disabled = state.busy || input.dataset.baseDisabled === "1";
    });
  }

  function renderModels() {
    const status = state.status || {};
    const paths = status.paths || {};
    const installed = (status.models || []).filter(
      (model) => model && model.available !== false
    );
    const candidates = status.modelCandidates || [];

    clear(els.modelList);
    els.modelPath.textContent =
      paths.modelScan || paths.modelLibrary || "—";
    els.modelEmpty.hidden = installed.length > 0 || candidates.length > 0;
    els.modelInstall.hidden = installed.length > 0 || candidates.length === 0;

    if (installed.length) {
      const preferred =
        installed.find((model) => model.id === state.selectedModelId) ||
        installed.find((model) => model.id === status.selectedModelId) ||
        installed[0];
      state.selectedModelId = preferred.id;
      state.selectedCandidateId = "";
      for (const model of installed) {
        const meta = [model.adapter || model.family || "模型", model.source || ""]
          .filter(Boolean)
          .join(" · ");
        els.modelList.appendChild(
          makeCard({
            name: "setupModel",
            value: model.id,
            title: labelOf(model, "未命名模型"),
            meta,
            selected: model.id === state.selectedModelId,
            disabled: false,
            onSelect: () => {
              state.selectedModelId = model.id;
            },
          })
        );
      }
    } else if (candidates.length) {
      const usable = candidates.filter((item) => item.available);
      const existing = candidates.find(
        (item) => item.id === state.selectedCandidateId
      );
      if (!existing || (!existing.available && usable.length)) {
        state.selectedCandidateId = usable.length ? usable[0].id : candidates[0].id;
      }
      state.selectedModelId = "";
      for (const candidate of candidates) {
        const bits = [String(candidate.kind || "gguf").toUpperCase()];
        if (candidate.size) bits.push(formatBytes(candidate.size));
        els.modelList.appendChild(
          makeCard({
            name: "setupModel",
            value: candidate.id,
            title: labelOf(candidate, "未命名模型"),
            meta: bits.join(" · "),
            note: candidate.available
              ? candidate.installed
                ? "已安装"
                : ""
              : candidate.error || "这个模型不可安装",
            noteOk: Boolean(candidate.available && candidate.installed),
            selected: candidate.id === state.selectedCandidateId,
            disabled: !candidate.available,
            onSelect: () => {
              state.selectedCandidateId = candidate.id;
            },
          })
        );
      }
    } else {
      state.selectedModelId = "";
      state.selectedCandidateId = "";
    }

    if (state.busy && state.jobKind === "model") {
      setBadge(els.modelBadge, "安装中", "busy");
    } else if (status.modelReady) {
      setBadge(els.modelBadge, "已就绪", "ready");
    } else {
      setBadge(els.modelBadge, "待安装", "");
    }
  }

  function makeInstalledEnvRow(pack) {
    const card = text("div", "setup-card is-selected is-static");
    const main = text("span", "setup-card-main");
    main.appendChild(text("strong", "", labelOf(pack, "运行环境")));
    main.appendChild(
      text("span", "", [pack.adapter || "", pack.installedAt || pack.installed_at || ""].filter(Boolean).join(" · "))
    );
    main.appendChild(text("span", "setup-card-note is-ok", "已安装"));
    card.appendChild(main);
    return card;
  }

  function renderEnvironments() {
    const status = state.status || {};
    const paths = status.paths || {};
    const bundles = status.environmentBundles || [];

    clear(els.envList);
    els.envPath.textContent =
      paths.environmentScan || paths.environmentLibrary || paths.environmentPacks || "—";
    els.envInstall.hidden = Boolean(status.environmentReady) || bundles.length === 0;

    if (status.environmentReady) {
      els.envEmpty.hidden = true;
      els.envHint.textContent = "运行环境已经就绪，可以直接进入工作台。";
      const installed = (status.environmentPacks || []).filter(
        (pack) => pack && pack.installed
      );
      if (installed.length) {
        const grid = text("div", "setup-grid");
        installed.forEach((pack) => grid.appendChild(makeInstalledEnvRow(pack)));
        els.envList.appendChild(grid);
      } else {
        els.envList.appendChild(
          makeCard({
            static: true,
            selected: true,
            title: "运行环境已就绪",
            meta: "已安装",
            note: "可以进入工作台",
            noteOk: true,
          })
        );
      }
    } else {
      els.envEmpty.hidden = bundles.length > 0;
      els.envHint.textContent = status.modelReady
        ? "选择与模型匹配的运行环境包；安装完成后即可进入工作台。"
        : "先完成第 01 步安装模型，再选择并安装运行环境。";

      if (bundles.length) {
        const usable = [];
        bundles.forEach((bundle) => {
          (bundle.packs || []).forEach((pack) => {
            if (bundle.available !== false && pack.available !== false) {
              usable.push({ bundle, pack });
            }
          });
        });
        const current = usable.find(
          (item) =>
            item.bundle.id === state.selectedBundleId &&
            item.pack.id === state.selectedPackId
        );
        if (!current && usable.length) {
          state.selectedBundleId = usable[0].bundle.id;
          state.selectedPackId = usable[0].pack.id;
        } else if (!usable.length) {
          state.selectedBundleId = "";
          state.selectedPackId = "";
        }

        bundles.forEach((bundle) => {
          const group = text("div", "setup-bundle");
          const head = text(
            "p",
            "setup-bundle-head",
            labelOf(bundle, "环境包")
          );
          group.appendChild(head);
          if (bundle.available === false && bundle.error) {
            group.appendChild(text("p", "setup-bundle-error", bundle.error));
          }
          const grid = text("div", "setup-grid");
          (bundle.packs || []).forEach((pack) => {
            const packUnavailable =
              bundle.available === false || pack.available === false;
            const selected =
              bundle.id === state.selectedBundleId &&
              pack.id === state.selectedPackId;
            const meta = [
              String(pack.adapter || "").toUpperCase(),
              pack.archive || "",
            ]
              .filter(Boolean)
              .join(" · ");
            grid.appendChild(
              makeCard({
                name: "setupEnv",
                value: `${bundle.id}::${pack.id}`,
                bundleId: bundle.id,
                packId: pack.id,
                title: labelOf(pack, "运行环境"),
                meta,
                note: packUnavailable
                  ? bundle.error || pack.error || "环境包不可用"
                  : "",
                selected,
                disabled: packUnavailable,
                onSelect: () => {
                  state.selectedBundleId = bundle.id;
                  state.selectedPackId = pack.id;
                },
              })
            );
          });
          group.appendChild(grid);
          els.envList.appendChild(group);
        });
      } else {
        state.selectedBundleId = "";
        state.selectedPackId = "";
      }
    }

    if (state.busy && state.jobKind === "environment") {
      setBadge(els.envBadge, "安装中", "busy");
    } else if (status.environmentReady) {
      setBadge(els.envBadge, "已就绪", "ready");
    } else {
      setBadge(els.envBadge, "待安装", "");
    }
  }

  function updateControls() {
    const status = state.status || {};
    const busy = state.busy;
    const candidates = status.modelCandidates || [];
    const selectedCandidate = candidates.find(
      (item) => item.id === state.selectedCandidateId
    );
    els.close.disabled = busy;
    els.later.disabled = busy;
    els.rescan.disabled = busy;
    els.resetScan.disabled = busy;
    els.remind.disabled = busy;
    els.modelFolder.disabled = busy;
    els.envFolder.disabled = busy;
    els.modelInstall.disabled =
      busy || !selectedCandidate || selectedCandidate.available === false;
    els.envInstall.disabled =
      busy ||
      !status.modelReady ||
      !state.selectedBundleId ||
      !state.selectedPackId;
    els.install.disabled = busy || !status.modelReady || !status.environmentReady;
    els.install.textContent = "安装并进入";
  }

  function render() {
    renderModels();
    renderEnvironments();
    applyBusyRadios();
    updateControls();
  }

  // ------------------------------------------------------------------- status

  async function refreshStatus() {
    const data = await request(STATUS_URL);
    state.status = data || {};
    render();
    return state.status;
  }

  // -------------------------------------------------------------------- modal

  function visible(node) {
    return Boolean(
      node &&
        node.isConnected &&
        typeof node.getClientRects === "function" &&
        node.getClientRects().length
    );
  }

  function applyReminder() {
    if (!els.remind) return;
    const reminder = state.status && state.status.reminder;
    els.remind.value = ["always", "today", "never"].includes(reminder)
      ? reminder
      : "always";
  }

  function openModal() {
    state.lastFocus = document.activeElement;
    applyReminder();
    els.modal.hidden = false;
    document.body.classList.add("modal-open");
    const dialog = els.modal.querySelector(".modal");
    if (dialog) dialog.focus();
  }

  function focusFallback() {
    const modelButton = document.getElementById("modelSettingsBtn");
    if (visible(modelButton)) {
      modelButton.focus();
      return;
    }
    const first = [...document.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex="0"]'
    )].find(visible);
    if (first) first.focus();
  }

  function closeModal() {
    els.modal.hidden = true;
    if (!document.querySelector(".modal-backdrop:not([hidden])")) {
      document.body.classList.remove("modal-open");
    }
    const target = state.lastFocus;
    if (target !== document.body && visible(target)) {
      target.focus();
      return;
    }
    focusFallback();
  }

  function isModalOpen() {
    return !els.modal.hidden;
  }

  function visibleFocusable() {
    return [...els.modal.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]'
    )].filter((node) => node.getClientRects().length > 0);
  }

  function onKeyDown(event) {
    if (!isModalOpen()) return;
    if (event.key === "Escape") {
      if (state.busy) return;
      event.preventDefault();
      closeModal();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = visibleFocusable();
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = document.activeElement;
    if (!els.modal.contains(active) || !focusable.includes(active)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    } else if (event.shiftKey && active === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  // -------------------------------------------------------------------- jobs

  async function pollJob(jobId) {
    for (let attempt = 0; attempt < 1800; attempt += 1) {
      let data;
      try {
        data = await request(`${JOB_URL}${encodeURIComponent(jobId)}`);
      } catch (error) {
        throw new Error(`无法读取安装进度：${error.message}`);
      }
      const job = data.job || {};
      const percent = Number(job.progress);
      setProgress(
        Number.isFinite(percent) ? percent : 0,
        job.message || job.state || "正在安装…"
      );
      if (job.error) setStatus(job.error, true);
      if (job.state === "done") {
        setProgress(100, job.message || "安装完成");
        return job;
      }
      if (job.state === "error") {
        throw new Error(job.error || job.message || "安装失败");
      }
      await sleep(POLL_MS);
    }
    throw new Error("安装超时，请重试");
  }

  async function runJob(kind, start, doneMessage) {
    if (state.busy) return false;
    state.busy = true;
    state.jobKind = kind;
    setStatus("");
    applyBusyRadios();
    updateControls();
    render();
    setProgress(0, "正在准备安装…");
    try {
      const response = await start();
      if (!response || !response.jobId) {
        throw new Error("安装任务没有返回任务编号");
      }
      await pollJob(response.jobId);
      await refreshStatus();
      setStatus(doneMessage());
      return true;
    } catch (error) {
      setStatus(error.message || "安装失败", true);
      return false;
    } finally {
      state.busy = false;
      state.jobKind = "";
      hideProgress();
      applyBusyRadios();
      render();
    }
  }

  async function installModel() {
    const candidateId = state.selectedCandidateId;
    if (!candidateId) {
      setStatus("请先选择一个模型", true);
      return;
    }
    await runJob(
      "model",
      () => postJson(MODEL_INSTALL_URL, { candidateId }),
      () =>
        state.status && state.status.modelReady
          ? "模型安装完成。接下来选择并安装运行环境。"
          : "模型安装完成，但模型仍未就绪，请检查模型库后重新扫描。"
    );
  }

  async function installEnvironment() {
    const bundleId = state.selectedBundleId;
    const packId = state.selectedPackId;
    if (!bundleId || !packId) {
      setStatus("请先选择一个运行环境", true);
      return;
    }
    if (!state.status || !state.status.modelReady) {
      setStatus("请先安装模型，再安装运行环境", true);
      return;
    }
    await runJob(
      "environment",
      () => postJson(ENV_INSTALL_URL, { bundleId, packId }),
      () =>
        state.status && state.status.environmentReady
          ? "运行环境安装完成，可以进入工作台。"
          : "环境安装已完成，但状态仍未就绪，请重新扫描。"
    );
  }

  // ------------------------------------------------------------------ actions

  async function later() {
    if (state.busy) return;
    const mode = (els.remind && els.remind.value) || "always";
    try {
      await postJson(REMINDER_URL, { mode });
    } catch (error) {
      setStatus(error.message || "保存提醒设置失败", true);
      return;
    }
    state.promptSuppressed = true;
    closeModal();
  }

  async function rescan() {
    if (state.busy) return;
    setStatus("正在重新扫描模型与环境…");
    try {
      const paths = (state.status && state.status.paths) || {};
      const body = {};
      if (paths.modelScan && paths.modelScan !== paths.modelLibrary) {
        body.modelFolder = paths.modelScan;
      }
      if (
        paths.environmentScan &&
        paths.environmentScan !== paths.environmentPacks
      ) {
        body.environmentFolder = paths.environmentScan;
      }
      const data = await postJson(SCAN_URL, body);
      state.status = data || {};
      render();
      setStatus("扫描完成。");
    } catch (error) {
      setStatus(error.message || "扫描失败", true);
    } finally {
      updateControls();
    }
  }

  async function pickFolder(kind) {
    if (state.busy) return;
    const api = window.pywebview && window.pywebview.api;
    if (!api || typeof api.pick_import_folder !== "function") {
      setStatus(
        "当前窗口不支持选择文件夹，请使用“打开模型库”或把文件放入默认库。",
        true
      );
      return;
    }
    let picked;
    try {
      picked = await api.pick_import_folder();
    } catch (error) {
      setStatus(error.message || "无法打开文件夹选择窗口", true);
      return;
    }
    if (!picked || picked.cancelled) return;
    if (!picked.ok || !picked.path) {
      setStatus(picked.error || "没有选择文件夹", true);
      return;
    }
    setStatus(`正在扫描 ${picked.path}…`);
    try {
      const body =
        kind === "model"
          ? { modelFolder: picked.path }
          : { environmentFolder: picked.path };
      const data = await postJson(SCAN_URL, body);
      state.status = data || {};
      render();
      setStatus("扫描完成。");
    } catch (error) {
      setStatus(error.message || "扫描失败", true);
    } finally {
      updateControls();
    }
  }

  async function resetScan() {
    if (state.busy) return;
    setStatus("正在恢复默认扫描位置…");
    try {
      const data = await postJson(SCAN_URL, { reset: true });
      state.status = data || {};
      render();
      setStatus("已恢复默认扫描位置。");
    } catch (error) {
      setStatus(error.message || "恢复默认扫描失败", true);
    } finally {
      updateControls();
    }
  }

  async function openModelLibrary() {
    closeModal();
    if (els.modelModal) els.modelModal.hidden = true;
    const trigger = document.getElementById("modelSettingsBtn");
    if (trigger) trigger.click();
  }

  async function manualOpen() {
    if (els.modelModal) els.modelModal.hidden = true;
    let failure = null;
    try {
      await refreshStatus();
    } catch (error) {
      failure = error;
    }
    openModal();
    setStatus(
      failure ? failure.message || "无法读取设置状态" : "",
      Boolean(failure)
    );
  }

  async function waitForEngine() {
    const started = Date.now();
    let failures = 0;
    while (Date.now() - started < 120000) {
      let data = null;
      try {
        data = await request(ENGINE_URL);
        failures = 0;
      } catch (error) {
        failures += 1;
        if (failures >= 8) {
          showBoot("无法连接本地服务，正在重新载入…", true);
          await sleep(1500);
          window.location.reload();
          return;
        }
      }
      const engine = (data && data.engine) || {};
      if (engine.state === "ready") {
        showBoot("引擎已就绪，正在进入工作台…", false);
        await sleep(400);
        window.location.reload();
        return;
      }
      if (engine.state === "error") {
        showBoot(
          `引擎启动失败：${engine.error || engine.detail || "未知原因"}。正在重新载入以显示错误详情…`,
          true
        );
        await sleep(2200);
        window.location.reload();
        return;
      }
      showBoot(
        engine.detail ||
          (engine.state === "starting" ? "正在启动引擎…" : "正在等待引擎…"),
        false
      );
      await sleep(POLL_MS);
    }
    showBoot("引擎启动超时，正在重新载入…", true);
    await sleep(1800);
    window.location.reload();
  }

  async function finishSetup() {
    const status = state.status || {};
    if (state.busy || !status.modelReady || !status.environmentReady) return;
    const modelId = state.selectedModelId || status.selectedModelId;
    const model = (status.models || []).find(
      (item) => item.id === modelId && item.available !== false
    );
    if (!modelId || !model) {
      setStatus("请选择一个可用的模型再进入工作台", true);
      return;
    }
    state.busy = true;
    applyBusyRadios();
    updateControls();
    setStatus("正在完成设置…");
    try {
      await postJson(COMPLETE_URL, { modelId });
    } catch (error) {
      state.busy = false;
      applyBusyRadios();
      updateControls();
      setStatus(error.message || "无法完成设置", true);
      return;
    }
    state.busy = false;
    hideProgress();
    setStatus("");
    closeModal();
    showBoot("正在启动引擎…", false);
    await waitForEngine();
  }

  // ------------------------------------------------------------------- wiring

  els.install.addEventListener("click", () => guard(finishSetup()));
  els.later.addEventListener("click", () => guard(later()));
  els.rescan.addEventListener("click", () => guard(rescan()));
  els.resetScan.addEventListener("click", () => guard(resetScan()));
  els.modelFolder.addEventListener("click", () => guard(pickFolder("model")));
  els.envFolder.addEventListener("click", () => guard(pickFolder("environment")));
  els.modelInstall.addEventListener("click", () => guard(installModel()));
  els.envInstall.addEventListener("click", () => guard(installEnvironment()));
  els.openLibrary.addEventListener("click", () => guard(openModelLibrary()));
  if (els.open) els.open.addEventListener("click", () => guard(manualOpen()));
  els.close.addEventListener("click", () => {
    if (!state.busy) closeModal();
  });
  els.modal.addEventListener("click", (event) => {
    if (event.target === els.modal && !state.busy) closeModal();
  });
  document.addEventListener("keydown", onKeyDown);

  guard(
    refreshStatus().then(() => {
      const status = state.status || {};
      if (status.completed === true) return;
      if (status.prompt === true && !state.promptSuppressed) openModal();
    })
  );
})();
