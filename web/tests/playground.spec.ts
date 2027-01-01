import AxeBuilder from '@axe-core/playwright';
import {
  expect,
  test,
  type BrowserContext,
  type Page,
} from '@playwright/test';
import {
  focusSourceEditor,
  modelSource,
  replaceSource,
  sourceOutput,
  startLocalRequestAudit,
  waitForReady,
} from './helpers';

const validCompact =
  'domain sample { owner: "team" entity Customer @ 1 (additive) { @key customerId: uuid displayName?: string } }';
const invalidSource = 'this is not valid Modelable source';
const importedSource =
  'domain imported { owner: "team" entity Imported @ 1 (additive) { @key importedId: uuid } }';
const runtimeManifest = '**/python/runtime-manifest.json';
const localRequestAudits = new WeakMap<BrowserContext, () => void>();

test.beforeEach(({ context }) => {
  localRequestAudits.set(context, startLocalRequestAudit(context));
});

test.afterEach(({ context }) => {
  localRequestAudits.get(context)?.();
  localRequestAudits.delete(context);
});

function artifactOutput(page: Page) {
  return page.locator('.artifact-editor .view-lines');
}

async function openGraphTab(page: Page): Promise<void> {
  await page.getByRole('tab', { name: 'Graph' }).click();
}

async function graphZoom(page: Page): Promise<number> {
  return page
    .locator('.graph-panel .react-flow__viewport')
    .evaluate((element) => {
      const transform = (element as HTMLElement).style.transform;
      const match = transform.match(/scale\(([\d.]+)\)/);
      if (match?.[1] === undefined) {
        throw new Error(`Missing graph scale: ${transform}`);
      }
      return Number(match[1]);
    });
}

function rectanglesOverlap(
  left: { x: number; y: number; width: number; height: number },
  right: { x: number; y: number; width: number; height: number },
): boolean {
  return (
    left.x < right.x + right.width &&
    left.x + left.width > right.x &&
    left.y < right.y + right.height &&
    left.y + left.height > right.y
  );
}

function generateButton(page: Page) {
  return page
    .getByRole('navigation', { name: 'Playground actions' })
    .getByRole('button', { name: 'Generate' });
}

async function generateWorkspace(page: Page): Promise<void> {
  await generateButton(page).click();
  // Wait for the requested operation, not just the Output tab. Compiler
  // performance budgets remain enforced by the dedicated conformance test.
  await expect(page.getByRole('status')).toContainText('Generation complete', {
    timeout: 10_000,
  });
}

async function createWorkspaceFile(
  page: Page,
  path: string,
  source: string,
): Promise<void> {
  await page.getByRole('button', { name: 'New file' }).click();
  await page.getByPlaceholder('file.mdl').fill(path);
  await page.getByRole('button', { name: 'Add' }).click();
  await replaceSource(page, source);
}

function artifactList(page: Page) {
  return page.getByRole('list', { name: 'Generated artifacts' });
}

async function selectArtifact(page: Page, name: string): Promise<void> {
  await artifactList(page)
    .getByRole('button', { name, exact: true })
    .click();
}

async function seedStoredWorkspace(page: Page, value: unknown): Promise<void> {
  await page.evaluate(async (record) => {
    await new Promise<void>((resolve, reject) => {
      const request = indexedDB.open('modelable-playground', 1);
      request.onupgradeneeded = () => {
        if (!request.result.objectStoreNames.contains('workspaces')) {
          request.result.createObjectStore('workspaces', { keyPath: 'id' });
        }
      };
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const database = request.result;
        const transaction = database.transaction('workspaces', 'readwrite');
        transaction.objectStore('workspaces').put(record);
        transaction.oncomplete = () => {
          database.close();
          resolve();
        };
        transaction.onerror = () => reject(transaction.error);
      };
    });
  }, value);
}

test('initializes locally and supports the complete editor workflow', async ({
  page,
  browserName,
}) => {
  test.setTimeout(90_000);
  let releaseManifest!: () => void;
  const manifestGate = new Promise<void>((resolve) => {
    releaseManifest = resolve;
  });
  await page.route(runtimeManifest, async (route) => {
    await manifestGate;
    await route.continue();
  });

  await page.goto('?test=1', { waitUntil: 'domcontentloaded' });
  if (browserName === 'chromium') {
    expect(
      await page.evaluate(() => typeof globalThis.EditContext),
    ).toBe('function');
  }
  const actions = [
    page.getByRole('button', { name: 'Validate' }),
    page.getByRole('button', { name: 'Format' }),
    generateButton(page),
  ];
  await expect(page.getByRole('status')).toHaveText(/initializing compiler/i);
  for (const action of actions) {
    await expect(action).toBeDisabled();
  }
  releaseManifest();
  await waitForReady(page);
  await page.unroute(runtimeManifest);

  await expect(sourceOutput(page)).toContainText(/entity\s*Customer/);
  await page.getByRole('button', { name: 'New file' }).click();
  await page.getByPlaceholder('file.mdl').fill('scratch.mdl');
  await page.getByRole('button', { name: 'Add' }).click();
  await expect(
    page.getByRole('button', { name: 'scratch.mdl', exact: true }),
  ).toHaveAttribute(
    'aria-current',
    'true',
  );
  await replaceSource(page, invalidSource);
  await expect(sourceOutput(page)).toHaveText(invalidSource);
  await actions[0].click();
  await expect(page.getByTestId('diagnostics')).toContainText('PARSE', {
    timeout: 10_000,
  });

  await replaceSource(page, validCompact);
  await expect(sourceOutput(page)).toHaveText(validCompact);
  await actions[1].click();
  await expect
    .poll(() => page.locator('.source-editor .view-line').count())
    .toBeGreaterThan(1);
  await focusSourceEditor(page);
  await page.keyboard.press('Control+z');
  await expect(page.locator('.source-editor .view-line')).toHaveCount(1);
  await expect(sourceOutput(page)).toContainText(
    /domain\s*sample.*displayName\?:\s*string/,
  );
  await actions[1].click();
  await expect
    .poll(() => page.locator('.source-editor .view-line').count())
    .toBeGreaterThan(1);

  await generateWorkspace(page);
  await page.getByRole('tab', { name: 'Output' }).click();
  const scratchArtifact = artifactList(page)
    .getByRole('button')
    .filter({ hasText: 'sample.Customer' });
  await expect(scratchArtifact).toHaveCount(1);
  await selectArtifact(page, (await scratchArtifact.getAttribute('aria-label')) ?? '');
  await expect(artifactOutput(page)).toContainText(
    /"title":\s+"Customer"/,
  );

  await page.getByRole('tab', { name: 'Problems' }).click();
  await replaceSource(page, `${validCompact}\n`);
  await page.getByRole('tab', { name: 'Output' }).click();
  await expect(page.getByText('No artifact yet')).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Download all' }),
  ).toHaveCount(0);

  await page
    .getByLabel('Import workspace files')
    .setInputFiles({
    name: 'imported.mdl',
    mimeType: 'text/plain',
    buffer: Buffer.from(importedSource),
  });
  await expect(sourceOutput(page)).toContainText(/domain\s*imported/);
  await generateWorkspace(page);
  await page.getByRole('tab', { name: 'Output' }).click();
  const importedArtifact = artifactList(page)
    .getByRole('button')
    .filter({ hasText: 'Imported' });
  await expect(importedArtifact).toHaveCount(1);
  await selectArtifact(
    page,
    (await importedArtifact.getAttribute('aria-label')) ?? '',
  );
  await expect(artifactOutput(page)).toContainText(
    /"title":\s+"Imported"/,
  );

  const sourceDownloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export source' }).click();
  const sourceDownload = await sourceDownloadPromise;
  expect(sourceDownload.suggestedFilename()).toBe('imported.mdl');

  const artifactDownloadPromise = page.waitForEvent('download');
  const importedLabel =
    (await importedArtifact.getAttribute('aria-label')) ?? '';
  await page
    .getByRole('button', { name: `Download ${importedLabel}` })
    .click();
  const artifactDownload = await artifactDownloadPromise;
  expect(artifactDownload.suggestedFilename()).toMatch(/\.json$/);

  await expect(page.getByTestId('metrics')).toContainText(
    /initialization\s+\d+\.\d ms/i,
  );
  await expect(page.getByTestId('metrics')).toContainText(
    /operation\s+\d+\.\d ms/i,
  );
});

test('creates, validates, and restores a multi-file workspace', async ({
  page,
}) => {
  test.setTimeout(120_000);

  await page.goto('?test=1');
  await waitForReady(page);
  await createWorkspaceFile(
    page,
    'orders.mdl',
    'domain orders { owner: "orders-team" entity Order @ 1 (additive) { @key orderId: uuid } }',
  );
  await page.getByRole('button', { name: 'sales.mdl', exact: true }).click();
  await replaceSource(
    page,
    'domain sales { owner: "sales-team" entity Order @ 1 (additive) { @key orderId: uuid } }',
  );
  await page.getByRole('button', { name: 'Validate' }).click();
  await expect(page.getByRole('status')).toContainText(
    /validation complete.*0 diagnostics/i,
  );
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          (
            globalThis as typeof globalThis & {
              __modelableWorkspaceSourceUris?: string[];
            }
          ).__modelableWorkspaceSourceUris,
      ),
    )
    .toEqual([
      'file:///billing.mdl',
      'file:///customer.mdl',
      'file:///oms.mdl',
      'file:///orders.mdl',
      'file:///payments.mdl',
      'file:///sales.mdl',
      'file:///workspace.mdl',
    ]);

  await page.getByRole('button', { name: 'orders.mdl', exact: true }).click();
  await expect(page.getByText('Saved locally')).toBeVisible();
  await page.reload();
  await waitForReady(page);
  await expect(
    page.getByRole('button', { name: 'orders.mdl', exact: true }),
  ).toHaveAttribute('aria-current', 'true');
  await expect(sourceOutput(page)).toContainText(/domain\s*orders/);
});

// The "Language services synchronized" transition is genuinely slow under load
// -- the worker has to boot a Python runtime -- so its waits allow 30s rather
// than 10s.
//
// Two causes of its flakiness are fixed rather than retried around. It asserted
// that the *transient* "Synchronizing language services…" status was visible,
// which a browser cannot hold open and which synchronization usually wins --
// App.test.tsx covers that transient status with the debounce held open
// instead. And the status really did stick: a save landing after
// synchronization re-ran the status effect for an already-accepted revision,
// so the UI claimed to be synchronizing forever (App.test.tsx pins that too).
//
// All three causes are fixed, so the retries are gone with them.
//
// The third was read off an instrumented browser run, not inferred:
// `onDiagnostics` for a revision and the status effect ran in the same
// millisecond, the effect still seeing the previous revision in
// `languageRevisionRef` because the dispatch had not been committed yet. It
// reset the status for a revision the controller had already accepted, and
// `synchronize` then did nothing -- the revision was accepted -- so nothing
// reported again and the status stayed at "Synchronizing…" for good. The ref
// lags by a render; the controller does not, so App.tsx asks the controller
// too (`isSynchronized`).
//
// Measured: before the fix the test failed in three of four `--repeat-each=3`
// rounds under parallel load; after it, sixteen consecutive rounds are clean.
test.describe('cross-file live diagnostics', () => {
  test('provides cross-file live diagnostics, completion, and hover accessibly', async ({
    page,
  }) => {
    await page.goto('?test=1');
    await waitForReady(page);
    const customerSource = [
      'domain imported {',
      '  owner: "team"',
      '  entity Imported @ 1 (additive) {',
      '    @key imported_id: uuid',
      '    imported_name: string',
      '  }',
      '}',
    ].join('\n');
    const orderSource =
      'domain sales { owner: "team" entity Order @ 1 (additive) { @key order_id: uuid } }';
    await page
      .getByLabel('Import workspace files')
      .setInputFiles([
        {
          name: 'imported.mdl',
          mimeType: 'text/plain',
          buffer: Buffer.from(customerSource),
        },
        {
          name: 'order.mdl',
          mimeType: 'text/plain',
          buffer: Buffer.from(orderSource),
        },
      ]);
    await page.getByRole('button', { name: 'order.mdl', exact: true }).click();
    await replaceSource(page, `${orderSource} {`);
    await expect(page.getByTestId('diagnostics')).toContainText('PARSE', {
      timeout: 10_000,
    });
    await replaceSource(page, orderSource);
    await expect(page.getByTestId('diagnostics')).toContainText(
      'No diagnostics',
      { timeout: 10_000 },
    );
    await expect(
      page.getByText('Language services synchronized'),
    ).toBeVisible({ timeout: 30_000 });

    await createWorkspaceFile(page, 'completion.mdl', 'dom');
    await expect(
      page.getByText('Language services synchronized'),
    ).toBeVisible({ timeout: 30_000 });
    await page.evaluate(() => {
      const target = globalThis as typeof globalThis & {
        __modelableBrowserCompiler?: {
          completion(...args: unknown[]): Promise<unknown>;
          hover(...args: unknown[]): Promise<unknown>;
        };
        __modelableCompletionInvoked?: boolean;
        __modelableHoverInvoked?: boolean;
        __modelableHoverResult?: unknown;
        __modelableHoverArgs?: unknown[];
      };
      const client = target.__modelableBrowserCompiler;
      if (client === undefined) {
        throw new Error('Test client was not exposed');
      }
      const completion = client.completion.bind(client);
      const hover = client.hover.bind(client);
      client.completion = async (...args) => {
        target.__modelableCompletionInvoked = true;
        return completion(...args);
      };
      client.hover = async (...args) => {
        target.__modelableHoverInvoked = true;
        target.__modelableHoverArgs = args;
        const result = await hover(...args);
        target.__modelableHoverResult = result;
        return result;
      };
    });
    await focusSourceEditor(page);
    await page.keyboard.press('Control+End');
    await page.keyboard.press('Control+Space');
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              globalThis as typeof globalThis & {
                __modelableCompletionInvoked?: boolean;
              }
            ).__modelableCompletionInvoked,
        ),
      )
      .toBe(true);
    await expect(page.locator('.suggest-widget')).toBeVisible();
    await expect(page.locator('.suggest-widget')).toContainText('domain');
    await page.keyboard.press('Escape');
    await expect(page.locator('.suggest-widget')).toBeHidden();

    await page.getByRole('button', { name: 'imported.mdl', exact: true }).click();
    await modelSource(page).focus();
    await expect(modelSource(page)).toBeFocused();
    await page.keyboard.press('Control+Home');
    for (let line = 0; line < 3; line += 1) {
      await page.keyboard.press('ArrowDown');
    }
    const hoverCharacter = 10;
    for (let index = 0; index < hoverCharacter; index += 1) {
      await page.keyboard.press('ArrowRight');
    }
    await page.keyboard.press('Control+k');
    await page.keyboard.press('Control+i');
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              globalThis as typeof globalThis & {
                __modelableHoverInvoked?: boolean;
              }
            ).__modelableHoverInvoked,
        ),
      )
      .toBe(true);
    expect(
      await page.evaluate(
        () =>
          (
            globalThis as typeof globalThis & {
              __modelableHoverArgs?: unknown[];
            }
          ).__modelableHoverArgs,
      ),
    ).toEqual([
      expect.objectContaining({
        uri: 'file:///imported.mdl',
        line: 3,
        character: hoverCharacter,
      }),
    ]);
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              globalThis as typeof globalThis & {
                __modelableHoverResult?: {
                  hover?: { markdown?: string } | null;
                };
              }
            ).__modelableHoverResult?.hover?.markdown,
        ),
      )
      .toContain('imported_id');

    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth ===
          document.documentElement.clientWidth,
      ),
    ).toBe(true);
    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(accessibility.violations).toEqual([]);
  });
});

test('offers recovery without rendering corrupt stored source', async ({
  page,
}) => {
  await page.goto('?test=1');
  await waitForReady(page);
  await seedStoredWorkspace(page, {
    id: 'local',
    schemaVersion: 99,
    source: '<script>not markup</script>',
  });

  await page.reload();
  await expect(
    page.getByText('Stored workspace needs recovery'),
  ).toBeVisible();
  await expect(page.locator('body')).not.toContainText('not markup');
  await page.getByRole('button', { name: 'Reset local workspace' }).click();
  await expect(
    page.getByRole('button', { name: 'customer.mdl', exact: true }),
  ).toBeVisible();
});

test('keeps editing available when IndexedDB is unavailable', async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(globalThis, 'indexedDB', {
      configurable: true,
      value: undefined,
    });
  });
  await page.goto('?test=1');
  await waitForReady(page);
  await expect(page.getByText(/memory-only/i)).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Retry storage' }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Validate' })).toBeEnabled();
});

test('keeps keyboard access clear and treats hostile-looking source as text', async ({
  page,
}) => {
  await page.goto('?test=1');
  await waitForReady(page);

  await page.getByRole('link', { name: 'Skip to source' }).focus();
  await page.keyboard.press('Enter');
  await expect(modelSource(page)).toBeFocused();

  const hostileSource = [
    'globalThis.__modelablePwned = true;',
    '__import__("os").system("echo no")',
    '<img src=x onerror="globalThis.__modelablePwned=true">',
  ].join('\n');
  await replaceSource(page, hostileSource);
  await page.keyboard.press('Control+Shift+Enter');

  await expect(page.getByTestId('diagnostics')).toContainText('PARSE', { timeout: 15_000 });
  expect(
    await page.evaluate(
      () =>
        '__modelablePwned' in
        (globalThis as typeof globalThis & {
          __modelablePwned?: boolean;
        }),
    ),
  ).toBe(false);
  await expect(page.locator('img')).toHaveCount(0);
});

test('retains the labeled textarea fallback when EditContext is unavailable', async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== 'chromium', 'EditContext is Chromium-only; Firefox always uses the textarea fallback');
  await page.addInitScript(() => {
    Object.defineProperty(globalThis, 'EditContext', {
      configurable: true,
      value: undefined,
    });
  });
  await page.goto('');
  await waitForReady(page);

  const fallback = page.locator(
    'textarea[aria-label^="Model source"]',
  );
  await expect(fallback).toBeAttached();
  await page.getByRole('link', { name: 'Skip to source' }).focus();
  await page.keyboard.press('Enter');
  await expect(fallback).toBeFocused();

  await page.getByRole('button', { name: 'New file' }).click();
  await page.getByPlaceholder('file.mdl').fill('scratch.mdl');
  await page.getByRole('button', { name: 'Add' }).click();
  await replaceSource(page, validCompact);
  await page.keyboard.press('Control+Shift+Enter');
  await expect(page.getByRole('status')).toHaveText(
    /validation complete/i,
  );
  await expect(page.getByTestId('diagnostics')).toContainText(
    'No diagnostics',
  );
});

test('has no automated accessibility violations when ready', async ({
  page,
}) => {
  await page.goto('');
  await waitForReady(page);

  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test('allows Monaco to apply its runtime styles and bundled icon font', async ({
  page,
}) => {
  const cspViolations: string[] = [];
  page.on('console', (message) => {
    if (
      message.type() === 'error' &&
      message.text().includes('Content Security Policy')
    ) {
      cspViolations.push(message.text());
    }
  });

  await page.goto('');
  await waitForReady(page);
  await page.evaluate(async () => {
    const font = new FontFace(
      'modelable-csp-font-probe',
      'url(data:font/ttf;base64,AAEAAA==)',
    );
    await font.load().catch(() => undefined);
  });

  expect(cspViolations).toEqual([]);
});

test('keeps the desktop editor workspace within a bounded page height', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto('');
  await waitForReady(page);

  const dimensions = await page.evaluate(() => ({
    documentHeight: document.documentElement.scrollHeight,
    viewportHeight: window.innerHeight,
    sourceEditorHeight:
      document.querySelector('.source-editor')?.getBoundingClientRect().height ??
      0,
  }));

  expect(dimensions.documentHeight).toBeLessThanOrEqual(dimensions.viewportHeight);
  expect(dimensions.sourceEditorHeight).toBeGreaterThan(0);
});

test('stacks content without horizontal overflow at 320 CSS pixels', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('');
  await waitForReady(page);

  for (const control of await page
    .getByRole('navigation', { name: 'Playground actions' })
    .getByRole('button')
    .all()) {
    await control.scrollIntoViewIfNeeded();
    await expect(control).toBeVisible();
    const box = await control.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(320);
  }

  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth ===
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
});

test('does not expose the compiler client without explicit test opt-in', async ({
  page,
}) => {
  await page.goto('');
  await waitForReady(page);

  expect(
    await page.evaluate(
      () => '__modelableBrowserCompiler' in globalThis,
    ),
  ).toBe(false);
});

test('disposes the page client on pagehide exactly once', async ({ page }) => {
  await page.goto('?test=1');
  await waitForReady(page);

  const result = await page.evaluate(async () => {
    const client = (
      globalThis as typeof globalThis & {
        __modelableBrowserCompiler?: {
          openWorkspace(
            workspaceRevision: number,
            sources: unknown[],
          ): Promise<unknown>;
          dispose(): void;
        };
      }
    ).__modelableBrowserCompiler;
    if (client === undefined) {
      throw new Error('Test client was not exposed');
    }
    globalThis.dispatchEvent(new PageTransitionEvent('pagehide'));
    globalThis.dispatchEvent(new PageTransitionEvent('pagehide'));
    return client.openWorkspace(1, []).then(
      () => ({ resolved: true }),
      (error: { message?: string }) => ({
        resolved: false,
        message: error.message,
      }),
    );
  });

  expect(result).toEqual({
    resolved: false,
    message: 'Compiler client has been disposed',
  });
});

// Separately flaky, and not diagnosed: this failed twice in twenty-two
// `--repeat-each=3` rounds while the cross-file live diagnostics flake was
// being measured, each time by reaching the 45s budget with no error badge.
//
// Fourteen further rounds did not reproduce it -- ten at the usual worker
// count and four at `--workers=100%`, roughly 1,400 test runs, instrumented to
// report whether the abort had fired and what the status read. The difference
// from the rounds that did fail is external load: two large Rust workspaces
// were building at the time. `readWheelUrls` runs only after Pyodide boots and
// loads four packages, about five seconds unloaded, so the budget is plausibly
// what gives way under that saturation.
//
// Plausible is not measured, so nothing is changed here. Widening the budget
// on this reasoning is exactly the wrong move: an earlier timeout-widening
// diagnosis for the cross-file test was wrong, and the real causes were a
// transient-status assertion and two status-reset defects. Reproduce it under
// comparable load before treating it as a timing problem.
test('retries a failed runtime manifest request without losing editor text', async ({
  page,
  context,
}) => {

  // Service workers cache the runtime manifest, so a network abort would be
  // bypassed. Disable SW registration for this test so the retry path is
  // exercised deterministically.
  await context.addInitScript(() => {
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: undefined,
    });
  });

  let failedOnce = false;
  await page.route(runtimeManifest, async (route) => {
    if (!failedOnce) {
      failedOnce = true;
      await route.abort();
      return;
    }
    await route.continue();
  });

  await page.goto('?test=1');
  await expect(page.locator('.badge--error[role="alert"]')).toHaveText(
    /compiler runtime initialization failed/i,
    { timeout: 45_000 },
  );

  const retainedSource = 'domain retained { owner: "local" }';
  await replaceSource(page, retainedSource);
  await page.unroute(runtimeManifest);
  await page.getByRole('button', { name: 'Retry compiler' }).click();
  await waitForReady(page);
  await expect(sourceOutput(page)).toContainText(/domain\s*retained/);
});

test('graph panel toolbar includes export buttons', async ({
  page,
}) => {
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  await expect(
    graphSection.getByRole('region', { name: 'Model graph' }),
  ).toBeVisible({ timeout: 15_000 });

  const svgButton = graphSection.getByRole('button', { name: 'Export SVG' });
  const pngButton = graphSection.getByRole('button', { name: 'Export PNG' });
  await expect(svgButton).toBeVisible();
  await expect(pngButton).toBeVisible();
});

test('graph panel shows projection and lineage mode tabs', async ({
  page,
}) => {
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  await expect(
    graphSection.getByRole('region', { name: 'Model graph' }),
  ).toBeVisible({ timeout: 30_000 });

  const toolbar = graphSection.getByRole('toolbar', { name: 'Graph mode' });
  await expect(toolbar.getByText('Domain')).toBeVisible();
  await expect(toolbar.getByText('Entity')).toBeVisible();
  await expect(toolbar.getByText('Projection')).toBeVisible();
  await expect(toolbar.getByText('Lineage')).toBeVisible();

  await toolbar.getByText('Projection').click();
  await expect(
    toolbar.getByRole('button', { name: 'Projection' }),
  ).toHaveAttribute('aria-pressed', 'true');

  await toolbar.getByText('Lineage').click();
  await expect(
    toolbar.getByRole('button', { name: 'Lineage' }),
  ).toHaveAttribute('aria-pressed', 'true');
});

test('graph panel renders laid out nodes for every mode', async ({ page }) => {
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  const toolbar = graphSection.getByRole('toolbar', { name: 'Graph mode' });
  const nodes = graphSection.locator('.react-flow__node');

  await expect(nodes.first()).toBeVisible({ timeout: 30_000 });
  await expect(graphSection.getByRole('alert')).toHaveCount(0);
  await expect(graphSection.getByText('Laying out graph...')).toHaveCount(0);

  for (const mode of ['Entity', 'Projection', 'Lineage'] as const) {
    await toolbar.getByRole('button', { name: mode }).click();
    await expect(nodes.first()).toBeVisible({ timeout: 30_000 });
    await expect(graphSection.getByRole('alert')).toHaveCount(0);
  }
});

test('graph nodes retain semantic styling in light and dark themes', async ({
  page,
}) => {
  await page.addInitScript(() => {
    localStorage.setItem('modelable:theme', 'light');
  });
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  const flowNode = graphSection.locator('.react-flow__node').first();
  const domainNode = graphSection.locator('.graph-node--domain').first();
  const kindBadge = domainNode.locator('.graph-node__kind');

  await expect(domainNode).toBeVisible({ timeout: 30_000 });
  await expect(flowNode).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(domainNode).toHaveCSS('padding', '6px 10px');
  await expect(domainNode).toHaveCSS('border-radius', '6px');
  await expect(kindBadge).toHaveCSS('display', 'flex');

  await flowNode.focus();
  await expect(flowNode).toHaveCSS('outline-color', 'rgb(37, 99, 235)');

  await page.getByRole('button', { name: /Theme:/ }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await expect(domainNode).toHaveCSS(
    'background-color',
    'rgb(39, 52, 73)',
  );
  await flowNode.focus();
  await expect(flowNode).toHaveCSS('outline-color', 'rgb(96, 165, 250)');
});

test('graph keeps dense modes readable and clear of navigation overlays', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  const toolbar = graphSection.getByRole('toolbar', { name: 'Graph mode' });
  const nodes = graphSection.locator('.react-flow__node');

  for (const mode of ['Entity', 'Projection'] as const) {
    await toolbar.getByRole('button', { name: mode }).click();
    await expect(nodes.first()).toBeVisible({ timeout: 30_000 });
    // Entity layout runs downwards; projection layout runs rightwards.
    // Wait for the requested layout rather than the previous mode's nodes.
    const targetHandle = mode === 'Entity' ? 'top' : 'left';
    await expect(
      graphSection.locator(`.react-flow__handle-${targetHandle}`).first(),
    ).toBeVisible();
    await expect.poll(() => graphZoom(page)).toBeGreaterThanOrEqual(0.8);

    const overlays = [
      await graphSection.locator('.react-flow__controls').boundingBox(),
    ];
    const minimap = graphSection.locator('.react-flow__minimap');
    if ((await minimap.count()) > 0) {
      overlays.push(await minimap.boundingBox());
    }
    const visibleOverlays = overlays.filter((box) => box !== null);
    const nodeBoxes = await nodes.evaluateAll((elements) =>
      elements.map((element) => {
        const bounds = element.getBoundingClientRect();
        return {
          x: bounds.x,
          y: bounds.y,
          width: bounds.width,
          height: bounds.height,
        };
      }),
    );

    for (const overlay of visibleOverlays) {
      expect(
        nodeBoxes.some((box) => rectanglesOverlap(box, overlay)),
      ).toBe(false);
    }
  }

  const fittedZoom = await graphZoom(page);
  await graphSection.locator('.react-flow__controls-zoomin').click();
  await expect.poll(() => graphZoom(page)).toBeGreaterThan(fittedZoom);
  await graphSection.locator('.react-flow__controls-fitview').click();
  await expect.poll(() => graphZoom(page)).toBeCloseTo(fittedZoom, 3);
});

test('graph uses ultrawide space with compact responsive navigation', async ({
  page,
}) => {
  await page.setViewportSize({ width: 2560, height: 1440 });
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  await graphSection
    .getByRole('toolbar', { name: 'Graph mode' })
    .getByRole('button', { name: 'Entity' })
    .click();
  await expect(graphSection.locator('.react-flow__node').first()).toBeVisible({
    timeout: 30_000,
  });

  const workbenchWidth = await page
    .locator('.workbench')
    .evaluate((element) => element.getBoundingClientRect().width);
  expect(workbenchWidth).toBeGreaterThanOrEqual(2500);
  await expect.poll(() => graphZoom(page)).toBeGreaterThanOrEqual(0.8);

  const controls = await graphSection
    .locator('.react-flow__controls')
    .boundingBox();
  expect(controls).not.toBeNull();
  expect(controls!.width).toBeGreaterThan(controls!.height);

  const minimap = graphSection.locator('.react-flow__minimap');
  await expect(minimap).toBeVisible();
  const minimapBox = await minimap.boundingBox();
  expect(minimapBox).not.toBeNull();
  expect(minimapBox!.width).toBeLessThanOrEqual(146);
  expect(minimapBox!.height).toBeLessThanOrEqual(106);
});

test('graph panel follows the source as it changes', async ({ page }) => {
  await page.goto('?test=1');
  await waitForReady(page);
  await openGraphTab(page);

  const graphSection = page.getByTestId('graph');
  const nodes = graphSection.locator('.react-flow__node');
  await expect(nodes.first()).toBeVisible({ timeout: 30_000 });

  await page.getByRole('button', { name: 'New file' }).click();
  await page.getByPlaceholder('file.mdl').fill('warehouse.mdl');
  await page.getByRole('button', { name: 'Add' }).click();
  await replaceSource(
    page,
    'domain warehouse { owner: "ops" entity Pallet @ 1 (additive) { @key palletId: uuid } }',
  );

  await expect(graphSection.getByText('warehouse')).toBeVisible({
    timeout: 45_000,
  });
  await expect(graphSection.getByText('Pallet')).toBeVisible();
});

test('renders bottom panel with diagnostics, artifacts, compatibility, and governance tabs', async ({
  page,
}) => {
  await page.goto('?test=1');
  await waitForReady(page);

  const bottomPanel = page.getByTestId('bottom-panel');
  await expect(bottomPanel).toBeVisible();

  const toolbar = bottomPanel.getByRole('tablist', {
    name: 'Bottom panel tabs',
  });
  await expect(toolbar.getByText('Problems')).toBeVisible();
  await expect(toolbar.getByText('Compatibility')).toBeVisible();
  await expect(toolbar.getByText('Governance')).toBeVisible();

  await toolbar.getByText('Compatibility').click();
  await expect(page.getByTestId('analysis')).toBeVisible();

  await toolbar.getByText('Governance').click();
  await expect(page.getByTestId('analysis')).toBeVisible();

  await toolbar.getByText('Problems').click();
  await expect(page.getByTestId('diagnostics')).toBeVisible();
});
