const fs = require('fs');
const path = require('path');

const vscode = require('vscode');
const {
  LanguageClient,
  RevealOutputChannelOn,
} = require('vscode-languageclient/node');

let client;

/**
 * Resolution order:
 *   1. `modelable.serverCommand` setting — explicit `[command, ...args]` override.
 *   2. `modelable.pythonPath` setting — interpreter launched as `<pythonPath> -m modelable.lsp`.
 *   3. The repo-local `cli/.venv` next to this extension (development checkout of modelable itself).
 *   4. `modelable lsp` resolved from PATH (the CLI installed into the host project's environment).
 */
function resolveServerOptions(context, vscodeApi = vscode) {
  const config = vscodeApi.workspace.getConfiguration('modelable');

  const serverCommand = config.get('serverCommand');
  if (Array.isArray(serverCommand) && serverCommand.length > 0) {
    const [command, ...args] = serverCommand;
    return server(command, args, { source: '"modelable.serverCommand" setting' });
  }

  const pythonPath = config.get('pythonPath');
  if (typeof pythonPath === 'string' && pythonPath.trim().length > 0) {
    return server(
      pythonPath,
      ['-m', 'modelable.lsp'],
      { source: '"modelable.pythonPath" setting' },
    );
  }

  const repoRoot = path.resolve(context.extensionPath, '..');
  const cliRoot = path.join(repoRoot, 'cli');
  const repoLocalPython = process.platform === 'win32'
    ? path.join(cliRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(cliRoot, '.venv', 'bin', 'python');
  if (fs.existsSync(repoLocalPython)) {
    return server(
      repoLocalPython,
      ['-m', 'modelable.lsp'],
      { cwd: cliRoot, source: 'repo-local cli/.venv (development checkout)' },
    );
  }

  return server('modelable', ['lsp'], {
    source: '"modelable" resolved from PATH',
  });
}

function server(command, args, { cwd, source }) {
  const options = cwd ? { cwd } : {};
  return { command, args, cwd, source, options };
}

async function activate(context, deps = {}) {
  const vscodeApi = deps.vscodeApi || vscode;
  const LanguageClientCtor = deps.LanguageClientClass || LanguageClient;
  const outputChannel = vscodeApi.window.createOutputChannel('Modelable LSP', { log: true });
  const { command, args, source, options } = resolveServerOptions(context, vscodeApi);
  outputChannel.appendLine(`Starting Modelable language server via ${source}: ${command} ${args.join(' ')}`);

  const serverOptions = {
    command,
    args,
    options,
  };

  const clientOptions = {
    documentSelector: [
      { scheme: 'file', language: 'mdl' },
    ],
    synchronize: {
      fileEvents: vscodeApi.workspace.createFileSystemWatcher('**/*.mdl'),
    },
    outputChannel,
    revealOutputChannelOn: RevealOutputChannelOn.Error,
  };

  const nextClient = new LanguageClientCtor(
    'modelable',
    'Modelable Language Server',
    serverOptions,
    clientOptions,
  );

  try {
    await nextClient.start();
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    outputChannel.dispose();
    vscodeApi.window.showErrorMessage(
      `Modelable LSP failed to start using "${command} ${args.join(' ')}" (${source}). ` +
      'Install the modelable CLI in this project (see docs/getting-started.md) so "modelable" ' +
      'is on PATH, or set "modelable.pythonPath"/"modelable.serverCommand" to point at an ' +
      `interpreter or command that has it. Details: ${reason}`
    );
    throw error;
  }

  client = nextClient;
  context.subscriptions.push(
    client,
    outputChannel,
  );
}

async function deactivate() {
  if (client) {
    await client.stop();
    client = undefined;
  }
}

module.exports = {
  activate,
  deactivate,
};
