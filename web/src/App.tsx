import {
  useCallback,
  useEffect,
  useReducer,
  useRef,
  useState,
  useMemo,
} from 'react';

import {
  initialAppState,
  workspaceAppReducer,
  type WorkspaceAppState,
} from './app-state';
import {
  BrowserCompilerClient,
  BrowserCompilerError,
  COMPILE_TARGET_LABELS,
  type BrowserCompilerClientLike,
  type CompileTarget,
} from './client';
import { normalizeDiagnosticsByUri } from './diagnostics';
import type { BrowserDiagnostic } from './protocol';
import customerSource from './example-customer.mdl?raw';
import salesSource from './example-sales.mdl?raw';
import omsSource from './example-oms.mdl?raw';
import paymentsSource from './example-payments.mdl?raw';
import billingSource from './example-billing.mdl?raw';
import workspaceSource from './example-workspace.mdl?raw';
import { SourceEditor } from './editor/SourceEditor';
import type { SourceEditorHandle } from './editor/types';
import {
  downloadText,
  downloadRecoveryData,
  readOverlayFile,
  type ImportedWorkspaceFile,
  sanitizeDownloadName,
} from './files';
import { usePersistentWorkspace } from './usePersistentWorkspace';
import { WorkspaceRecovery } from './WorkspaceRecovery';
import { WorkspaceFiles } from './WorkspaceFiles';
import { BrowserLanguageServiceController } from './language/BrowserLanguageServiceController';
import {
  createDefaultWorkspace,
  mutateWorkspace,
  mutateWorkspaceBatch,
  pathFromSourceUri,
  sourceUriFromPath,
  workspaceSources,
  type PlaygroundWorkspace,
  type WorkspaceMutation,
} from './workspace';
import {
  IndexedDbWorkspaceRepository,
  type WorkspaceRepository,
} from './workspace-repository';
import { CompatibilityView, GovernanceView } from './analysis/AnalysisViews';
import { useAnalysisData } from './analysis/useAnalysisData';
import { QueryPanel } from './analysis/QueryPanel';
import { GraphPanelContainer } from './visualization/GraphPanelContainer';
import { ResizableLayout } from './layout/ResizableLayout';
import { BottomPanel } from './layout/BottomPanel';
import { WorkbenchHeader } from './layout/WorkbenchHeader';
import { OVERLAY_SUPPORTED_TARGETS, Toolbar } from './layout/Toolbar';
import { MetricsFooter } from './layout/MetricsFooter';
import { ViewTabs, type MobileView } from './layout/ViewTabs';
import { RightPanel, type RightPanelTab } from './layout/RightPanel';
import { CommandPalette, type CommandPaletteCommand } from './layout/CommandPalette';
import { ShortcutsHelp, type ShortcutEntry } from './layout/ShortcutsHelp';
import { ToastProvider, useToasts } from './Toast';
import { toErrorMessage } from './errors';
import { OutputPanel } from './output/OutputPanel';
import { useTheme, type ThemePreference } from './theme';
import {
  createPlaygroundPluginRegistry,
  type PlaygroundPlugin,
} from './plugins/registry';

const createBrowserCompilerClient = (): BrowserCompilerClientLike =>
  new BrowserCompilerClient();
const createWorkspaceRepository = (): WorkspaceRepository => {
  if (globalThis.indexedDB === undefined) {
    const unavailable = async (): Promise<never> => {
      throw new Error('IndexedDB is unavailable');
    };
    return {
      load: unavailable,
      save: unavailable,
      remove: unavailable,
    };
  }
  return new IndexedDbWorkspaceRepository(globalThis.indexedDB);
};
const performanceNow = (): number => performance.now();

const extensionMap: Record<CompileTarget, string> = {
  jsonSchema: '.json',
  typescript: '.ts',
  'sql-postgres': '.sql',
  'sql-clickhouse': '.sql',
  protobuf: '.proto',
  rust: '.rs',
  java: '.java',
  go: '.go',
  csharp: '.cs',
  markdown: '.md',
  python: '.py',
};

export interface AppProps {
  createClient?: () => BrowserCompilerClientLike;
  createRepository?: () => WorkspaceRepository;
  now?: () => number;
  confirmReplace?: (message: string) => boolean;
  download?: typeof downloadText;
  plugins?: readonly PlaygroundPlugin[];
}

function asCompilerError(error: unknown): BrowserCompilerError {
  if (error instanceof BrowserCompilerError) {
    return error;
  }
  return new BrowserCompilerError(
    'COMPILER_FAILED',
    'Compiler request failed',
  );
}

function hasErrorDiagnostics(
  diagnostics: { severity: string }[],
): boolean {
  return diagnostics.some((diagnostic) => diagnostic.severity === 'error');
}

function isTerminalLanguageError(error: BrowserCompilerError): boolean {
  return (
    error.code === 'COMPILER_FAILED' ||
    error.code === 'INITIALIZATION_FAILED' ||
    error.code === 'UNSUPPORTED_PROTOCOL'
  );
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  if (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target.isContentEditable
  ) {
    return true;
  }
  // Monaco's native EditContext input surface is a plain
  // `<div role="textbox">` -- not a textarea and not contentEditable --
  // so it would otherwise slip past the checks above.
  return target.closest('[role="textbox"], .monaco-editor') !== null;
}

function exposeWorkspaceSourcesForTest(
  sources: ReturnType<typeof workspaceSources>,
): void {
  if (
    typeof window === 'undefined' ||
    new URLSearchParams(window.location.search).get('test') !== '1'
  ) {
    return;
  }
  (
    globalThis as typeof globalThis & {
      __modelableWorkspaceSourceUris?: string[];
    }
  ).__modelableWorkspaceSourceUris = sources.map((source) => source.uri);
}

export function App(props: AppProps) {
  return (
    <ToastProvider>
      <AppInner {...props} />
    </ToastProvider>
  );
}

function AppInner({
  createClient = createBrowserCompilerClient,
  createRepository = createWorkspaceRepository,
  now = performanceNow,
  confirmReplace = globalThis.confirm,
  download = downloadText,
  plugins = [],
}: AppProps) {
  const pluginRegistry = useMemo(
    () => createPlaygroundPluginRegistry(plugins),
    [plugins],
  );
  const initialWorkspaceRef = useRef(
    createDefaultWorkspace([
      { path: 'customer.mdl', content: customerSource },
      { path: 'sales.mdl', content: salesSource },
      { path: 'oms.mdl', content: omsSource },
      { path: 'payments.mdl', content: paymentsSource },
      { path: 'billing.mdl', content: billingSource },
      { path: 'workspace.mdl', content: workspaceSource },
    ]),
  );
  const [repository] = useState(() => createRepository());
  const persistentWorkspace = usePersistentWorkspace({
    repository,
    defaultWorkspace: initialWorkspaceRef.current,
  });
  const [state, dispatch] = useReducer(
    workspaceAppReducer,
    initialWorkspaceRef.current,
    (workspace): WorkspaceAppState => {
      const { revision: _revision, ...appState } = initialAppState;
      return { ...appState, workspace };
    },
  );
  const [clientAttempt, setClientAttempt] = useState(0);
  const [statusIsError, setStatusIsError] = useState(false);
  const [languageController, setLanguageController] =
    useState<BrowserLanguageServiceController | null>(null);
  const [languageStatus, setLanguageStatus] = useState(
    'Language services starting…',
  );
  const [languageCanRetry, setLanguageCanRetry] = useState(false);
  const [overlayText, setOverlayText] = useState<string | null>(null);
  const [overlayFileName, setOverlayFileName] = useState<string | null>(null);
  const [overlayError, setOverlayError] = useState<string | null>(null);
  const { preference: themePreference, resolvedTheme, setPreference: setThemePreference } = useTheme();
  const [mobileView, setMobileView] = useState<MobileView>('source');
  const [rightTab, setRightTab] = useState<RightPanelTab>('graph');
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [shortcutsHelpOpen, setShortcutsHelpOpen] = useState(false);
  const { push: pushToast } = useToasts();
  const sourceEditorRef = useRef<SourceEditorHandle>(null);
  const clientRef = useRef<BrowserCompilerClientLike>(null);
  const languageControllerRef =
    useRef<BrowserLanguageServiceController>(null);
  const operationPendingRef = useRef(false);
  const recoveryPendingRef = useRef(false);
  const workspaceRef = useRef(state.workspace);
  workspaceRef.current = state.workspace;
  const workspaceRevisionRef = useRef(state.workspace.revision);
  workspaceRevisionRef.current = state.workspace.revision;
  const languageRevisionRef = useRef(state.languageRevision);
  languageRevisionRef.current = state.languageRevision;

  useEffect(() => {
    if (workspaceRef.current !== persistentWorkspace.workspace) {
      workspaceRef.current = persistentWorkspace.workspace;
      dispatch({
        type: 'workspaceReplaced',
        workspace: persistentWorkspace.workspace,
      });
    }
  }, [persistentWorkspace.workspace]);

  useEffect(() => {
    const client = createClient();
    const controller = new BrowserLanguageServiceController(client, {
      onDiagnostics(revision, diagnostics) {
        if (
          languageControllerRef.current !== controller ||
          workspaceRef.current.revision !== revision
        ) {
          return;
        }
        setLanguageStatus('Language services synchronized');
        setLanguageCanRetry(false);
        dispatch({
          type: 'liveDiagnosticsPublished',
          revision,
          diagnostics,
        });
      },
      onError(error) {
        if (languageControllerRef.current !== controller) {
          return;
        }
        setLanguageStatus(error.message);
        setStatusIsError(true);
        if (isTerminalLanguageError(error)) {
          dispatch({
            type: 'runtimeFailed',
            message: error.message,
            duration: null,
          });
          setLanguageCanRetry(false);
        } else {
          setLanguageCanRetry(true);
        }
      },
    });
    const startedAt = now();
    clientRef.current = client;
    languageControllerRef.current = controller;
    setLanguageController(controller);
    setLanguageStatus('Language services starting…');
    setLanguageCanRetry(false);
    operationPendingRef.current = false;

    const exposedGlobal = globalThis as typeof globalThis & {
      __modelableBrowserCompiler?: BrowserCompilerClientLike;
    };
    if (
      typeof window !== 'undefined' &&
      new URLSearchParams(window.location.search).get('test') === '1'
    ) {
      exposedGlobal.__modelableBrowserCompiler = client;
    }

    const dispose = (): void => {
      if (languageControllerRef.current !== controller) {
        return;
      }
      languageControllerRef.current = null;
      clientRef.current = null;
      controller.dispose();
      setLanguageController(null);
      if (exposedGlobal.__modelableBrowserCompiler === client) {
        delete exposedGlobal.__modelableBrowserCompiler;
      }
    };
    const handlePageHide = (event: PageTransitionEvent): void => {
      recoveryPendingRef.current = event.persisted;
      dispose();
    };
    const handlePageShow = (event: PageTransitionEvent): void => {
      if (!event.persisted || !recoveryPendingRef.current) {
        return;
      }
      recoveryPendingRef.current = false;
      dispatch({ type: 'retryRequested' });
      setClientAttempt((attempt) => attempt + 1);
    };
    window.addEventListener('pagehide', handlePageHide);
    window.addEventListener('pageshow', handlePageShow);

    void client.initialize().then(
      () => {
        if (clientRef.current === client) {
          setStatusIsError(false);
          dispatch({ type: 'initialized', duration: now() - startedAt });
          controller.observe(workspaceRef.current);
          void controller.synchronize();
        }
      },
      (error: unknown) => {
        if (clientRef.current === client) {
          setStatusIsError(true);
          dispatch({
            type: 'runtimeFailed',
            message: asCompilerError(error).message,
            duration: now() - startedAt,
          });
        }
      },
    );

    return () => {
      window.removeEventListener('pagehide', handlePageHide);
      window.removeEventListener('pageshow', handlePageShow);
      dispose();
    };
  }, [clientAttempt, createClient, now]);

  useEffect(() => {
    if (
      state.runtime !== 'ready' ||
      persistentWorkspace.phase === 'restoring' ||
      persistentWorkspace.phase === 'recovery-required'
    ) {
      return;
    }
    const controller = languageControllerRef.current;
    if (controller === null) {
      return;
    }
    const sources = workspaceSources(persistentWorkspace.workspace);
    exposeWorkspaceSourcesForTest(sources);
    // Only claim to be synchronizing a revision that is not synchronized yet.
    // This effect also depends on the persistence phase, so a save landing
    // after the language service caught up ('saving' -> 'saved') re-runs it --
    // and resetting the status there left the UI claiming it was synchronizing
    // forever, because the controller has already accepted that revision and
    // so does no further work and never reports again.
    // Only claim to be synchronizing a revision that is not synchronized yet.
    // This effect also depends on the persistence phase, so a save landing
    // after the language service caught up ('saving' -> 'saved') re-runs it.
    // `languageRevisionRef` alone is not enough to decide that: it is assigned
    // during render, so a save landing in the window between `onDiagnostics`
    // setting the status and its dispatch being committed still sees the
    // previous revision. The controller is asked too, because it does not lag
    // -- and resetting the status for a revision it has already accepted left
    // the UI claiming to synchronize forever, since it then does no further
    // work and never reports again.
    const revision = persistentWorkspace.workspace.revision;
    if (
      languageRevisionRef.current !== revision &&
      !controller.isSynchronized(revision)
    ) {
      setLanguageStatus('Synchronizing language services…');
    }
    controller.observe(persistentWorkspace.workspace);
  }, [
    persistentWorkspace.phase,
    persistentWorkspace.workspace,
    state.runtime,
  ]);

  const runOperation = useCallback(
    async (operation: 'validate' | 'format' | 'generate'): Promise<void> => {
      if (state.runtime !== 'ready' || operationPendingRef.current) {
        return;
      }
      const client = clientRef.current;
      const sourceEditor = sourceEditorRef.current;
      if (client === null || sourceEditor === null) {
        return;
      }

      const currentSource = sourceEditor.getSource();
      if (currentSource !== undefined) {
        const currentWorkspace = workspaceRef.current;
        const activeFile = currentWorkspace.files.find(
          (file) => file.path === currentWorkspace.activeFile,
        );
        if (activeFile !== undefined && activeFile.content !== currentSource.text) {
          const syncedWorkspace = mutateWorkspace(currentWorkspace, {
            type: 'update',
            path: activeFile.path,
            content: currentSource.text,
          });
          workspaceRef.current = syncedWorkspace;
          persistentWorkspace.replace(syncedWorkspace);
          dispatch({
            type: 'workspaceMutated',
            mutation: {
              type: 'update',
              path: activeFile.path,
              content: currentSource.text,
            },
          });
        }
      }

      const workspace = workspaceRef.current;
      const sources = workspaceSources(workspace);
      exposeWorkspaceSourcesForTest(sources);
      const revision = workspace.revision;
      const activePath = workspace.activeFile;
      const activeFile = workspace.files.find(
        (file) => file.path === activePath,
      );
      const activeSource = sources.find(
        (source) => source.uri === sourceUriFromPath(activePath),
      );
      if (activeFile === undefined || activeSource === undefined) {
        return;
      }
      const startedAt = now();
      operationPendingRef.current = true;
      setStatusIsError(false);
      dispatch({ type: 'operationStarted', operation, revision });

      try {
        if (operation === 'validate') {
          const result = await client.openWorkspace(revision, sources);
          dispatch({
            type: 'operationSucceeded',
            operation,
            revision,
            diagnostics: result.diagnostics,
            duration: now() - startedAt,
          });
          setStatusIsError(false);
          return;
        }
        if (operation === 'format') {
          const result = await client.formatSource(activeSource);
          const currentWorkspace = workspaceRef.current;
          const currentFile = currentWorkspace.files.find(
            (file) => file.path === activePath,
          );
          if (
            result.replacement_text !== null &&
            !hasErrorDiagnostics(result.diagnostics) &&
            currentWorkspace.revision === revision &&
            currentWorkspace.activeFile === activePath &&
            currentFile?.version === activeFile.version
          ) {
            sourceEditor.applyFormattedText(
              activePath,
              result.replacement_text,
            );
          }
          dispatch({
            type: 'operationSucceeded',
            operation,
            revision,
            diagnostics: result.diagnostics,
            duration: now() - startedAt,
          });
          setStatusIsError(false);
          return;
        }

        const result = await client.compile(
          sources,
          state.compileTarget,
          overlayText ?? undefined,
        );
        const duration = now() - startedAt;
        if (
          hasErrorDiagnostics(result.diagnostics) ||
          result.artifacts.length === 0
        ) {
          setStatusIsError(true);
          dispatch({
            type: 'operationFailed',
            operation,
            revision,
            message: 'Generation failed',
            diagnostics: result.diagnostics,
            duration,
          });
          return;
        }
        setStatusIsError(false);
        dispatch({
          type: 'operationSucceeded',
          operation,
          revision,
          diagnostics: result.diagnostics,
          artifacts: result.artifacts,
          duration,
        });
        setRightTab('output');
      } catch (error: unknown) {
        const compilerError = asCompilerError(error);
        const duration = now() - startedAt;
        setStatusIsError(true);
        if (compilerError.code === 'COMPILER_FAILED') {
          dispatch({
            type: 'runtimeFailed',
            operation,
            revision,
            message: compilerError.message,
            duration,
          });
        } else {
          dispatch({
            type: 'operationFailed',
            operation,
            revision,
            message: compilerError.message,
            duration,
          });
        }
      } finally {
        operationPendingRef.current = false;
      }
    },
    [now, state.runtime, state.compileTarget, overlayText],
  );

  const handleValidate = useCallback((): void => {
    void runOperation('validate');
  }, [runOperation]);
  const handleFormat = useCallback((): void => {
    void runOperation('format');
  }, [runOperation]);
  const handleGenerate = useCallback((): void => {
    void runOperation('generate');
  }, [runOperation]);

  const replaceWorkspace = useCallback(
    (workspace: PlaygroundWorkspace, immediate = false): void => {
      workspaceRef.current = workspace;
      persistentWorkspace.replace(workspace, { immediate });
      setStatusIsError(false);
      dispatch({ type: 'workspaceReplaced', workspace });
    },
    [persistentWorkspace.replace],
  );

  const applyWorkspaceMutation = useCallback(
    (mutation: WorkspaceMutation, immediate = false): void => {
      replaceWorkspace(
        mutateWorkspace(workspaceRef.current, mutation),
        immediate,
      );
    },
    [replaceWorkspace],
  );

  const revealDiagnostic = useCallback(
    (diagnostic: BrowserDiagnostic): void => {
      if (diagnostic.line === null || diagnostic.column === null) {
        return;
      }
      const path = pathFromSourceUri(diagnostic.uri);
      if (!workspaceRef.current.files.some((file) => file.path === path)) {
        return;
      }
      applyWorkspaceMutation({ type: 'select', path }, true);
      setMobileView('source');
      sourceEditorRef.current?.revealPosition(
        path,
        diagnostic.line,
        diagnostic.column,
      );
    },
    [applyWorkspaceMutation],
  );

  const importWorkspaceFiles = useCallback(
    (files: ImportedWorkspaceFile[]): void => {
      const current = workspaceRef.current;
      const existingPaths = new Set(
        current.files.map((file) => file.path),
      );
      const mutations: WorkspaceMutation[] = files.map((file) =>
        existingPaths.has(file.path)
          ? { type: 'update', path: file.path, content: file.content }
          : { type: 'create', path: file.path, content: file.content },
      );
      if (mutations.length > 0) {
        replaceWorkspace(
          mutateWorkspaceBatch(current, mutations),
          true,
        );
      }
    },
    [replaceWorkspace],
  );

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent): void => {
      const commandModifier = event.ctrlKey || event.metaKey;
      if (
        commandModifier &&
        !event.shiftKey &&
        !event.altKey &&
        event.key.toLowerCase() === 'k'
      ) {
        event.preventDefault();
        setCommandPaletteOpen((isOpen) => !isOpen);
        return;
      }
      if (
        !commandModifier &&
        !event.shiftKey &&
        !event.altKey &&
        event.key === '?' &&
        !isEditableTarget(event.target)
      ) {
        event.preventDefault();
        setShortcutsHelpOpen((isOpen) => !isOpen);
        return;
      }
      if (
        state.runtime !== 'ready' ||
        operationPendingRef.current
      ) {
        return;
      }
      if (
        commandModifier &&
        event.shiftKey &&
        event.key === 'Enter'
      ) {
        event.preventDefault();
        handleValidate();
        return;
      }
      if (
        event.shiftKey &&
        event.altKey &&
        event.code === 'KeyF'
      ) {
        event.preventDefault();
        handleFormat();
        return;
      }
      if (
        commandModifier &&
        !event.shiftKey &&
        event.key === 'Enter'
      ) {
        event.preventDefault();
        handleGenerate();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleFormat, handleGenerate, handleValidate, state.runtime]);

  const retryCompiler = (): void => {
    const controller = languageControllerRef.current;
    languageControllerRef.current = null;
    clientRef.current = null;
    controller?.dispose();
    operationPendingRef.current = false;
    setStatusIsError(false);
    dispatch({ type: 'retryRequested' });
    setClientAttempt((attempt) => attempt + 1);
  };

  const exportSource = (): void => {
    const source = state.workspace.files.find(
      (file) => file.path === state.workspace.activeFile,
    );
    if (source === undefined) {
      return;
    }
    download(
      source.content,
      sanitizeDownloadName(source.path, '.mdl'),
      'text/plain',
    );
  };

  const handleRetryLanguageServices = useCallback((): void => {
    setLanguageStatus('Retrying language services…');
    setLanguageCanRetry(false);
    void languageControllerRef.current?.retry();
  }, []);

  const handleRetryStorage = useCallback((): void => {
    void persistentWorkspace.retry();
  }, [persistentWorkspace.retry]);

  const handleResetToDemo = useCallback((): void => {
    if (
      !confirmReplace(
        'Discard local changes and reload the built-in demo workspace?',
      )
    ) {
      return;
    }
    void persistentWorkspace.reset();
  }, [confirmReplace, persistentWorkspace.reset]);

  const handleCompileTargetChange = useCallback(
    (target: CompileTarget): void => {
      dispatch({ type: 'compileTargetSelected', target });
      if (!OVERLAY_SUPPORTED_TARGETS.has(target)) {
        setOverlayText(null);
        setOverlayFileName(null);
        setOverlayError(null);
      }
    },
    [],
  );

  const overlaySelectionRef = useRef(0);
  const handleOverlayFileSelected = useCallback((file: File): void => {
    const selection = ++overlaySelectionRef.current;
    readOverlayFile(file).then(
      (text) => {
        if (overlaySelectionRef.current !== selection) return;
        setOverlayText(text);
        setOverlayFileName(file.name);
        setOverlayError(null);
      },
      (error: unknown) => {
        if (overlaySelectionRef.current !== selection) return;
        setOverlayError(toErrorMessage(error, 'Could not read overlay file'));
      },
    );
  }, []);

  const handleOverlayCleared = useCallback((): void => {
    overlaySelectionRef.current += 1;
    setOverlayText(null);
    setOverlayFileName(null);
    setOverlayError(null);
  }, []);

  const sourceUris = workspaceSources(state.workspace).map(
    (source) => source.uri,
  );
  const markersByUri = normalizeDiagnosticsByUri(
    state.diagnostics,
    sourceUris,
  );
  const selectedArtifact =
    state.artifacts.find(
      (artifact) => artifact.path === state.selectedArtifactPath,
    ) ?? null;

  const handleExportArtifact = useCallback(
    (path: string): void => {
      const artifact = state.artifacts.find((item) => item.path === path);
      if (artifact === undefined) {
        return;
      }
      download(
        artifact.content,
        sanitizeDownloadName(artifact.path, extensionMap[state.compileTarget]),
        artifact.media_type,
      );
    },
    [download, state.artifacts, state.compileTarget],
  );

  const handleExportAllArtifacts = useCallback((): void => {
    for (const artifact of state.artifacts) {
      download(
        artifact.content,
        sanitizeDownloadName(artifact.path, extensionMap[state.compileTarget]),
        artifact.media_type,
      );
    }
  }, [download, state.artifacts, state.compileTarget]);

  const artifactIsStale =
    state.artifacts.length > 0 &&
    state.artifactRevision !== state.workspace.revision;
  const actionsDisabled =
    state.runtime !== 'ready' ||
    persistentWorkspace.phase === 'restoring' ||
    persistentWorkspace.phase === 'recovery-required';
  const diagnosticLabel = `${state.diagnostics.length} ${
    state.diagnostics.length === 1 ? 'diagnostic' : 'diagnostics'
  }`;
  const getWorkspace = useCallback(
    (): PlaygroundWorkspace => workspaceRef.current,
    [],
  );
  const analysisData = useAnalysisData({
    clientRef,
    runtimeReady: state.runtime === 'ready',
    workspaceRevisionRef,
  });
  const compatibilityIssueCount =
    analysisData.compatibility?.reports.filter(
      (report) => report.status === 'breaking',
    ).length ?? 0;
  const governanceFindingCount = analysisData.governance?.findings.length ?? 0;

  if (persistentWorkspace.phase === 'restoring') {
    return (
      <main className="workbench">
        <section className="workspace-loading" aria-live="polite">
          <p className="eyebrow">Local schema workbench</p>
          <h1>Modelable playground</h1>
          <p>Restoring local workspace…</p>
        </section>
      </main>
    );
  }

  if (
    persistentWorkspace.phase === 'recovery-required' &&
    persistentWorkspace.recovery !== null
  ) {
    return (
      <main className="workbench">
        <WorkspaceRecovery
          reason={persistentWorkspace.recovery.reason}
          onExport={() =>
            downloadRecoveryData(
              persistentWorkspace.recovery?.raw,
              download,
            )
          }
          onReset={() => void persistentWorkspace.reset()}
          onRetry={() => void persistentWorkspace.retry()}
        />
      </main>
    );
  }

  const activeFileContent =
    state.workspace.files.find((file) => file.path === state.workspace.activeFile)
      ?.content ?? '';

  const commands: CommandPaletteCommand[] = [];
  if (!actionsDisabled) {
    commands.push(
      {
        id: 'action-validate',
        group: 'Actions',
        label: 'Validate',
        hint: 'Ctrl+Shift+Enter',
        onRun: handleValidate,
      },
      {
        id: 'action-format',
        group: 'Actions',
        label: 'Format',
        hint: 'Shift+Alt+F',
        onRun: handleFormat,
      },
      {
        id: 'action-generate',
        group: 'Actions',
        label: 'Generate',
        hint: 'Ctrl+Enter',
        onRun: handleGenerate,
      },
    );
  }
  commands.push(
    {
      id: 'action-export-source',
      group: 'Actions',
      label: 'Export source',
      onRun: exportSource,
    },
    {
      id: 'action-reload-demo',
      group: 'Actions',
      label: 'Reload demo data',
      onRun: handleResetToDemo,
    },
  );
  if (state.runtime === 'failed') {
    commands.push({
      id: 'action-retry-compiler',
      group: 'Actions',
      label: 'Retry compiler',
      onRun: retryCompiler,
    });
  }
  if (state.runtime !== 'failed' && languageCanRetry) {
    commands.push({
      id: 'action-retry-language-services',
      group: 'Actions',
      label: 'Retry language services',
      onRun: handleRetryLanguageServices,
    });
  }
  if (persistentWorkspace.phase === 'memory-only') {
    commands.push({
      id: 'action-retry-storage',
      group: 'Actions',
      label: 'Retry storage',
      onRun: handleRetryStorage,
    });
  }
  if (!actionsDisabled) {
    for (const target of Object.keys(COMPILE_TARGET_LABELS) as CompileTarget[]) {
      commands.push({
        id: `target-${target}`,
        group: 'Target language',
        label: `Set target: ${COMPILE_TARGET_LABELS[target]}`,
        hint: target === state.compileTarget ? 'Current' : undefined,
        onRun: () => handleCompileTargetChange(target),
      });
    }
  }
  commands.push(
    {
      id: 'panel-files',
      group: 'Panels',
      label: 'View: Files',
      onRun: () => setMobileView('files'),
    },
    {
      id: 'panel-source',
      group: 'Panels',
      label: 'View: Source',
      onRun: () => setMobileView('source'),
    },
    {
      id: 'panel-graph',
      group: 'Panels',
      label: 'Inspect: Graph',
      onRun: () => {
        setRightTab('graph');
        setMobileView('inspect');
      },
    },
    {
      id: 'panel-output',
      group: 'Panels',
      label: 'Inspect: Output',
      onRun: () => {
        setRightTab('output');
        setMobileView('inspect');
      },
    },
    {
      id: 'panel-diagnostics',
      group: 'Panels',
      label: 'View: Diagnostics',
      onRun: () => setMobileView('analysis'),
    },
  );
  if (!actionsDisabled) {
    for (const file of state.workspace.files) {
      if (file.path === state.workspace.activeFile) {
        continue;
      }
      commands.push({
        id: `open-file-${file.path}`,
        group: 'Open file',
        label: file.path,
        onRun: () => {
          applyWorkspaceMutation({ type: 'select', path: file.path });
          setMobileView('source');
        },
      });
    }
  }
  commands.push({
    id: 'help-shortcuts',
    group: 'Help',
    label: 'Show keyboard shortcuts',
    hint: '?',
    onRun: () => setShortcutsHelpOpen(true),
  });

  const shortcuts: ShortcutEntry[] = [
    { keys: 'Ctrl/Cmd + K', description: 'Open the command palette' },
    { keys: 'Ctrl/Cmd + Shift + Enter', description: 'Validate' },
    { keys: 'Shift + Alt + F', description: 'Format' },
    { keys: 'Ctrl/Cmd + Enter', description: 'Generate' },
    { keys: '?', description: 'Show this keyboard shortcuts panel' },
    { keys: 'Esc', description: 'Close the command palette or this panel' },
  ];

  return (
    <main className="workbench" data-state={state.runtime} data-mobile-view={mobileView}>
      <WorkbenchHeader
        status={state.status}
        diagnosticLabel={diagnosticLabel}
        statusIsError={statusIsError}
        isWorking={state.runtime === 'working'}
        persistencePhase={persistentWorkspace.phase}
        languageStatus={languageStatus}
        themePreference={themePreference}
        resolvedTheme={resolvedTheme}
        onThemePreferenceChange={setThemePreference}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        onOpenShortcutsHelp={() => setShortcutsHelpOpen(true)}
      />
      <ShortcutsHelp
        open={shortcutsHelpOpen}
        shortcuts={shortcuts}
        onClose={() => setShortcutsHelpOpen(false)}
      />
      <CommandPalette
        open={commandPaletteOpen}
        commands={commands}
        onClose={() => setCommandPaletteOpen(false)}
      />
      <Toolbar
        runtime={state.runtime}
        compileTarget={state.compileTarget}
        actionsDisabled={actionsDisabled}
        languageCanRetry={languageCanRetry}
        persistencePhase={persistentWorkspace.phase}
        overlayFileName={overlayFileName}
        overlayError={overlayError}
        onExportSource={exportSource}
        onResetToDemo={handleResetToDemo}
        onValidate={handleValidate}
        onFormat={handleFormat}
        onGenerate={handleGenerate}
        onRetryCompiler={retryCompiler}
        onRetryLanguageServices={handleRetryLanguageServices}
        onRetryStorage={handleRetryStorage}
        onCompileTargetChange={handleCompileTargetChange}
        onOverlayFileSelected={handleOverlayFileSelected}
        onOverlayCleared={handleOverlayCleared}
      />
      <ViewTabs mobileView={mobileView} onChange={setMobileView} />
      <ResizableLayout
        mobileView={mobileView}
        explorer={
          <WorkspaceFiles
            workspace={state.workspace}
            disabled={actionsDisabled}
            onCreate={(path) => {
              applyWorkspaceMutation({ type: 'create', path }, true);
              setMobileView('source');
            }}
            onImport={importWorkspaceFiles}
            onRename={(from, to) =>
              applyWorkspaceMutation({
                type: 'rename',
                from,
                to,
              }, true)
            }
            onDelete={(path) => {
              if (confirmReplace(`Delete workspace file ${path}?`)) {
                applyWorkspaceMutation({
                  type: 'delete',
                  path,
                }, true);
              }
            }}
            onSelect={(path) => {
              applyWorkspaceMutation({ type: 'select', path });
              setMobileView('source');
            }}
          />
        }
        editor={
          <section
            className="editor-pane"
            id="source-editor"
            aria-label="Modelable source"
            tabIndex={-1}
            onFocus={(event) => {
              if (event.target === event.currentTarget) {
                sourceEditorRef.current?.focus();
              }
            }}
          >
            <SourceEditor
              ref={sourceEditorRef}
              files={state.workspace.files}
              activeFile={state.workspace.activeFile}
              markersByUri={markersByUri}
              languageController={languageController ?? undefined}
              getWorkspace={getWorkspace}
              onContentChange={(path, content) => {
                workspaceRef.current = mutateWorkspace(
                  workspaceRef.current,
                  { type: 'update', path, content },
                );
                persistentWorkspace.replace(workspaceRef.current);
                setStatusIsError(false);
                dispatch({
                  type: 'workspaceMutated',
                  mutation: { type: 'update', path, content },
                });
              }}
            />
          </section>
        }
        visualization={
          <RightPanel
            activeTab={rightTab}
            onTabChange={setRightTab}
            graph={
              <section
                className="graph-pane"
                aria-label="Model graph visualization"
                data-testid="graph"
              >
                <GraphPanelContainer
                  clientRef={clientRef}
                  runtimeReady={state.runtime === 'ready'}
                  languageRevision={state.languageRevision}
                />
              </section>
            }
            output={
              <OutputPanel
                artifacts={state.artifacts}
                selectedArtifactPath={state.selectedArtifactPath}
                isStale={artifactIsStale}
                disabled={actionsDisabled}
                onSelect={(path) =>
                  dispatch({ type: 'artifactSelected', path })
                }
                onDownload={handleExportArtifact}
                onDownloadAll={handleExportAllArtifacts}
                pluginRegistry={pluginRegistry}
              />
            }
          />
        }
        bottom={
          <BottomPanel
            diagnosticsCount={state.diagnostics.length}
            compatibilityCount={compatibilityIssueCount}
            governanceCount={governanceFindingCount}
            diagnostics={
              <section
                className="diagnostics"
                aria-label="Document diagnostics"
                data-testid="diagnostics"
              >
                <h2>Diagnostics</h2>
                {state.diagnostics.length > 0 ? (
                  <ul>
                    {state.diagnostics.map((diagnostic, index) => {
                      const path = pathFromSourceUri(diagnostic.uri);
                      const positioned =
                        diagnostic.line !== null && diagnostic.column !== null;
                      const location = positioned
                        ? `${path}:${diagnostic.line}:${diagnostic.column}`
                        : path;
                      const body = (
                        <>
                          <span className="diagnostics__location">
                            {location}
                          </span>
                          <strong>{diagnostic.code}</strong>{' '}
                          {diagnostic.message}
                        </>
                      );
                      return (
                        <li key={`${diagnostic.code}-${index}`}>
                          {positioned ? (
                            <button
                              type="button"
                              className="diagnostics__item"
                              onClick={() => revealDiagnostic(diagnostic)}
                            >
                              {body}
                            </button>
                          ) : (
                            <span className="diagnostics__item">{body}</span>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p>No diagnostics</p>
                )}
              </section>
            }
            compatibility={
              <div className="analysis-panel__body" data-testid="analysis">
                <CompatibilityView result={analysisData.compatibility} />
              </div>
            }
            governance={
              <div className="analysis-panel__body" data-testid="analysis">
                <GovernanceView result={analysisData.governance} />
              </div>
            }
            query={
              <QueryPanel
                clientRef={clientRef}
                runtimeReady={state.runtime === 'ready'}
                workspaceRevisionRef={workspaceRevisionRef}
              />
            }
          />
        }
      />
      <MetricsFooter
        initializationDuration={state.initializationDuration}
        lastOperationDuration={state.lastOperationDuration}
      />
    </main>
  );
}
