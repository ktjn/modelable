import * as assert from 'assert';
import * as path from 'path';

const { activate } = require('../../../extension');

suite('Modelable extension activation failure handling', () => {
  test('reports a clear error message and disposes output channel when LSP start fails', async () => {
    const errorMessages: string[] = [];
    let outputDisposed = false;
    let watcherDisposed = false;
    const outputChannel = {
      appendLine() {},
      dispose() {
        outputDisposed = true;
      },
    };
    const fakeVscode = {
      workspace: {
        getConfiguration: () => ({
          get: (key: string) => (key === 'serverCommand' ? ['missing-modelable', 'lsp'] : ''),
        }),
        createFileSystemWatcher: () => ({
          dispose() {
            watcherDisposed = true;
          },
        }),
      },
      window: {
        createOutputChannel: () => outputChannel,
        showErrorMessage: (message: string) => {
          errorMessages.push(message);
        },
      },
    };
    class FailingLanguageClient {
      async start(): Promise<void> {
        throw new Error('spawn missing-modelable ENOENT');
      }
    }

    const context = {
      extensionPath: path.resolve(__dirname, '../../..'),
      subscriptions: [],
    };

    await assert.rejects(
      () =>
        activate(context, {
          vscodeApi: fakeVscode,
          LanguageClientClass: FailingLanguageClient,
        }),
      /spawn missing-modelable ENOENT/,
    );

    assert.strictEqual(outputDisposed, true);
    assert.strictEqual(watcherDisposed, false);
    assert.strictEqual(errorMessages.length, 1);
    assert.match(errorMessages[0], /Modelable LSP failed to start/);
    assert.match(errorMessages[0], /spawn missing-modelable ENOENT/);
  });
});
