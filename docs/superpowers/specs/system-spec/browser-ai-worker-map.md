# Browser AI & worker lifetime map (bounded)

- Source: read from [compiler.worker.ts](../../../../web/src/compiler.worker.ts), [ai.worker.ts](../../../../web/src/ai/ai.worker.ts), [webgpu-provider.ts](../../../../web/src/ai/webgpu-provider.ts), [ollama-provider.ts](../../../../web/src/ai/ollama-provider.ts), [provider-state.ts](../../../../web/src/ai/provider-state.ts), and [index.html](../../../../web/index.html). Observed behavior only.
- Authority: existing source, [playground-design.md](../../../playground-design.md), and [browser-persistence-map.md](browser-persistence-map.md). Extends whole-product discovery under `MOD-ADOPT-04`.

## Workers and provider lifetimes

| Surface | Lifecycle & state | Protocol & boundary constraints |
|---|---|---|
| Pyodide compiler worker ([compiler.worker.ts](../../../../web/src/compiler.worker.ts)) | Single lazy `ensureInitialized()` promise; latches `initializationFailure` if startup fails; destroys intermediate PyProxies in `finally`. | Checks `BROWSER_COMPILER_PROTOCOL_VERSION`, validates runtime (`3.14` / Emscripten), reads same-origin `../python/runtime-manifest.json`, installs vendored wheels via `micropip.install(urls, deps=False)`, and emits sanitized error codes. |
| WebLLM AI worker ([ai.worker.ts](../../../../web/src/ai/ai.worker.ts), [webgpu-provider.ts](../../../../web/src/ai/webgpu-provider.ts)) | `WebGpuProvider.getWebLlmModels()` spawns a short-lived worker that terminates immediately after `list_models`. `WebGpuProvider.initialize()` spawns a session worker, loads `@mlc-ai/web-llm` `MLCEngine`, and calls `engine.reload(model, { context_window_size: 32768 })` on explicit user selection. `dispose()` posts `{ type: 'dispose' }` (`engine.unload()`), terminates the worker, and rejects pending completions with `PROVIDER_DISPOSED`. | Curated model IDs come from `CURATED_MODEL_IDS`; GPU adapter `maxStorageBufferBindingSize` filters tier suggestions (`fast`, `balanced`, `quality`). Model weights reside in browser/WebLLM storage, outside Modelable's `workspaces` IndexedDB store. |
| Ollama provider ([ollama-provider.ts](../../../../web/src/ai/ollama-provider.ts)) | Stateless `fetch`-based `LlmProvider` (`dispose()` is a no-op). `initialize()` probes `/api/tags` and checks that `this.model` is installed; `complete()` posts non-streaming `POST /api/chat`. | Hardcoded default `OLLAMA_DEFAULT_BASE_URL = 'http://localhost:11434'` matching the static `<meta http-equiv="Content-Security-Policy">` (`connect-src 'self' http://localhost:11434 http://127.0.0.1:11434;`). Arbitrary user-supplied localhost ports/URLs are intentionally not allowlisted. |
| Provider UI state machine ([provider-state.ts](../../../../web/src/ai/provider-state.ts)) | Pure reducer over `'idle' \| 'detecting' \| 'downloading' \| 'ready' \| 'error' \| 'unsupported'`; `set_provider_kind` resets back to initial state for `'webgpu'` or `'ollama'`. | Distinguishes explicit model download (`downloading` progress) from connection check (`detecting`) and hardware absence (`unsupported`). |

## Security, storage, and secret boundaries

- Static CSP in [index.html](../../../../web/index.html) enforces `default-src 'self'`, `script-src 'self' 'wasm-unsafe-eval'`, `worker-src 'self'`, `object-src 'none'`, `base-uri 'none'`, and restricts external network connections to local Ollama defaults.
- No cloud API keys or credentials are bundled or stored in `localStorage` or IndexedDB; IndexedDB `workspaces` records store only optional non-secret `metadata.lastAiAccept` (`provider`, `model`, `timestamp`).
- Manual real-model WebGPU/WebLLM chat conformance (`npm run test:e2e:manual` in `web/`) requires WebGPU hardware and remains outside automated headless CI.
