import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const mockDefaultRoutes = async (page, state = {}) => {
  await page.route(/^http:\/\/(?:localhost|127\.0\.0\.1):8000\/.*$/, async (route) => {
    const reqUrl = new URL(route.request().url());
    const path = reqUrl.pathname;
    const method = route.request().method();
    let body = { status: 'ok' };

    if (path === '/model/status') {
      body = state.modelStatus || {
        neural_net: { enabled: true, loaded: true, status: 'ready' },
        gguf_llm: { enabled: false, loaded: false, status: 'error' },
        voice: {
          stt: { provider: 'vosk', available: Boolean(state.localVoice) },
          tts: { provider: 'sapi', available: true },
          wake_word: { available: false },
        },
      };
    } else if (path === '/debug/health') {
      body = { status: 'ok', web_safe_mode: true };
    } else if (path === '/settings') {
      if (method === 'POST') {
        state.savedSettings = route.request().postDataJSON();
        body = { status: 'ok' };
      } else {
        body = state.initialSettings || { show_history: true };
      }
    } else if (path === '/memory') {
      state.memoryRequests = state.memoryRequests || [];
      state.memoryRequests.push({
        method,
        sessionId: reqUrl.searchParams.get('session_id'),
      });
      body = method === 'DELETE' ? { status: 'memory_cleared' } : [];
    } else if (path === '/command') {
      const command = route.request().postDataJSON();
      body =
        command.command === 'open settings' && !command.approval_token
          ? {
              response: 'Please confirm.',
              action_status: 'confirmation_required',
              approval_token: 'opaque-approval-token',
              sentiment: 'neutral',
            }
          : {
              response: 'Mock response.',
              action_status: 'succeeded',
              sentiment: 'neutral',
            };
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
};

test.beforeEach(async ({ page }) => {
  await mockDefaultRoutes(page);
  await page.goto('/', { waitUntil: 'domcontentloaded' });
});

test('app loads with title and primary voice control without runtime errors', async ({ page }) => {
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message));

  await expect(page.locator('text=MEERO')).toBeVisible();
  const mic = page.locator('button[aria-label*="listen"], button[aria-label*="Start listening"]');
  await expect(mic.first()).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test('typed command flow records history and can clear it', async ({ page }) => {
  await expect(page.getByLabel('Type command')).toBeVisible({ timeout: 8000 });

  await page.getByLabel('Type command').fill('what time is it');
  await page.getByLabel('Send command').click();

  await expect(page.getByText('what time is it').first()).toBeVisible();
  await expect(page.getByText('Mock response.').first()).toBeVisible();

  await page.getByLabel('Clear conversation history').click();
  await expect(page.getByText('what time is it')).toHaveCount(0);
});

test('comm log stays hidden by default and toggles via settings', async ({ page }) => {
  await mockDefaultRoutes(page, {
    initialSettings: { show_history: false },
  });
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByLabel('Type command')).toBeVisible({ timeout: 8000 });
  await page.getByLabel('Type command').fill('what time is it');
  await page.getByLabel('Send command').click();

  await expect(page.getByTestId('subtitle-bar')).toHaveCount(0);
  await expect(page.getByRole('complementary', { name: 'Conversation history' })).toHaveCount(0);

  await page.getByLabel('Open settings').click();
  await page.getByText('Show Comm Log (History)').click();
  await page.getByLabel('Close settings').click();

  const history = page.getByRole('complementary', { name: 'Conversation history' });
  await expect(history).toBeVisible();
  await expect(history).toContainText('what time is it');
  await expect(history).toContainText('Mock response.');
});

test('pending actions require an explicit confirmation', async ({ page }) => {
  await page.getByLabel('Type command').fill('open settings');
  await page.getByLabel('Send command').click();

  await expect(page.getByLabel('Action confirmation')).toBeVisible();
  await expect(page.getByLabel('Action confirmation').getByText('open settings')).toBeVisible();

  await page.getByRole('button', { name: 'Confirm' }).click();

  await expect(page.getByLabel('Action confirmation')).toHaveCount(0);
  await expect(page.getByText('Mock response.').first()).toBeVisible();
});

test('conversation history opens as a drawer on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel('Type command').fill('what time is it');
  await page.getByLabel('Send command').click();

  await page.getByLabel('Open conversation history').click();

  await expect(page.getByRole('complementary', { name: 'Conversation history' })).toBeVisible();
  await expect(page.getByLabel('Close history panel')).toBeVisible();
});

test('settings panel switches theme, saves preferences, and scopes memory requests by session_id', async ({ page }) => {
  const state = { initialSettings: { show_history: true } };
  await mockDefaultRoutes(page, state);
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByLabel('Open settings')).toBeVisible({ timeout: 8000 });
  await page.getByLabel('Open settings').click();

  await expect(page.getByText('Settings')).toBeVisible();
  await expect(page.getByText(/API: offline|API: online/)).toBeVisible();
  await expect(page.getByText(/Desktop: unknown|Desktop: safe|Desktop: local/)).toBeVisible();

  await page.getByRole('button', { name: /E\.D\.I\.T\.H/i }).click();
  await expect(page.locator('h1')).toContainText('E.D.I.T.H');
  await expect.poll(() => state.savedSettings?.theme).toBe('edith');

  await page.getByRole('button', { name: /^EXPORT$/i }).click();
  await page.getByRole('button', { name: /^ERASE$/i }).click();
  await page.getByRole('button', { name: /^CONFIRM$/i }).click();

  await expect.poll(() => state.memoryRequests?.length ?? 0).toBeGreaterThanOrEqual(2);
  for (const req of state.memoryRequests) {
    expect(req.sessionId).toBeTruthy();
    expect(req.sessionId).not.toBe('default');
  }
});

test('degraded neural net load error does not block the boot screen indefinitely', async ({ page }) => {
  await mockDefaultRoutes(page, {
    modelStatus: {
      neural_net: { enabled: true, loaded: false, status: 'error' },
      gguf_llm: { enabled: false, loaded: false, status: 'error' },
    },
  });
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect(page.getByLabel('Type command')).toBeVisible({ timeout: 8000 });
});

test('public health fallback or offline state does not crash the UI', async ({ page }) => {
  await expect(page.getByLabel('Open settings')).toBeVisible({ timeout: 8000 });

  await page.getByLabel('Open settings').click();
  await page.getByLabel('Refresh API status').click();

  await expect(page.getByText('Settings')).toBeVisible();
  await expect(page.getByText(/API: offline|API: online/)).toBeVisible();
});

test('typed fallback remains visible when speech is unavailable and preference is disabled', async ({ page }) => {
  await page.addInitScript(() => {
    delete window.SpeechRecognition;
    delete window.webkitSpeechRecognition;
  });
  await page.route(/^http:\/\/(?:localhost|127\.0\.0\.1):8000\/settings$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ text_input_enabled: false }),
    });
  });

  await page.reload();

  await expect(page.getByLabel('Type command')).toBeVisible({ timeout: 8000 });
  await expect(page.getByText(/Speech recognition is not available/i)).toBeVisible();
});

test('local voice streaming renders partial text and confirmation card', async ({ page }) => {
  await page.addInitScript(() => {
    class MockAudioContext {
      constructor() {
        this.sampleRate = 16000;
        this.state = 'running';
        this.destination = {};
      }
      resume() {
        return Promise.resolve();
      }
      close() {
        return Promise.resolve();
      }
      createMediaStreamSource() {
        return { connect: () => {} };
      }
      createScriptProcessor() {
        let timer = null;
        const processor = {
          onaudioprocess: null,
          connect: () => {
            window.mockAudioFrames = 0;
            timer = setInterval(() => {
              if (!processor.onaudioprocess) return;
              window.mockAudioFrames += 1;
              processor.onaudioprocess({
                inputBuffer: { getChannelData: () => new Float32Array(4096).fill(0.05) },
              });
            }, 25);
          },
          disconnect: () => {
            if (timer) clearInterval(timer);
          },
        };
        return processor;
      }
    }
    window.AudioContext = MockAudioContext;
    window.webkitAudioContext = MockAudioContext;
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: () =>
          Promise.resolve({
            getTracks: () => [{ stop: () => {} }],
          }),
      },
    });
  });

  await mockDefaultRoutes(page, {
    localVoice: true,
    initialSettings: { show_history: true, local_voice_enabled: true },
  });

  await page.route(/^http:\/\/(?:localhost|127\.0\.0\.1):8000\/voice-command\/stream$/, async (route) => {
    const ndjson = [
      JSON.stringify({ type: 'transcript', text: 'close notepad' }),
      JSON.stringify({ type: 'text_delta', text: 'Checking safety ' }),
      JSON.stringify({ type: 'text_delta', text: 'before proceeding.' }),
      JSON.stringify({
        type: 'text_final',
        transcript: 'close notepad',
        response: 'This action may delete data or change system settings. Say yes to continue or no to cancel.',
        action_status: 'confirmation_required',
        approval_token: 'voice-approval-1',
        sentiment: 'neutral',
        metadata: { engine: 'actions' },
      }),
      JSON.stringify({ type: 'done' }),
    ].join('\n') + '\n';

    const origin = route.request().headers().origin || 'http://127.0.0.1:5175';
    await route.fulfill({
      status: 200,
      contentType: 'application/x-ndjson',
      headers: {
        'Access-Control-Allow-Origin': origin,
        'Access-Control-Allow-Credentials': 'true',
      },
      body: ndjson,
    });
  });

  await page.reload({ waitUntil: 'domcontentloaded' });
  const mic = page.locator('button[aria-label*="Start listening"]').first();
  await expect(mic).toBeVisible({ timeout: 8000 });
  await mic.click();
  await expect(page.locator('button[aria-label*="Stop listening"]').first()).toBeVisible({ timeout: 5000 });
  await page.waitForFunction(() => window.mockAudioFrames >= 6);
  await page.locator('button[aria-label*="Stop listening"]').first().click();

  await expect(page.getByLabel('Action confirmation')).toBeVisible({ timeout: 8000 });
  await expect(page.getByRole('complementary', { name: 'Conversation history' })).toContainText('close notepad');
});

test('settings panel updates AI governance fallback mode and comm log renders grounded citations', async ({ page }) => {
  const state = {
    initialSettings: { show_history: true, ai_fallback_mode: 'full' },
  };
  await mockDefaultRoutes(page, state);
  await page.route(/^http:\/\/(?:localhost|127\.0\.0\.1):8000\/governance\/summary$/, async (route) => {
    const origin = route.request().headers().origin || 'http://127.0.0.1:5175';
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      headers: { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Credentials': 'true' },
      body: JSON.stringify({
        ai_fallback_mode: 'full',
        manifest: { status: 'verified', errors: [] },
        audit: { total_events: 3, guardrail_triggers: {} },
      }),
    });
  });
  await page.route(/^http:\/\/(?:localhost|127\.0\.0\.1):8000\/command$/, async (route) => {
    const origin = route.request().headers().origin || 'http://127.0.0.1:5175';
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      headers: { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Credentials': 'true' },
      body: JSON.stringify({
        response: 'Meero runs deterministic routing first [architecture.md:1-10].',
        action_status: 'succeeded',
        sentiment: 'neutral',
        metadata: { engine: 'local_llm', citations: [{ citation: 'architecture.md:1-10' }] },
      }),
    });
  });

  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByLabel('Type command').fill('how does routing work');
  await page.getByLabel('Send command').click();
  await expect(page.getByRole('complementary', { name: 'Conversation history' })).toContainText('architecture.md:1-10');

  await page.getByLabel('Open settings').click();
  await expect(page.getByText('AI GOVERNANCE')).toBeVisible();
  await expect(page.getByLabel('AI fallback mode')).toBeVisible();
  await page.getByLabel('AI fallback mode').selectOption('deterministic_only');
  await expect.poll(() => state.savedSettings?.ai_fallback_mode).toBe('deterministic_only');
});

test('main controls fit common screen sizes and pass serious accessibility checks', async ({ page }) => {
  await expect(page.getByLabel('Type command')).toBeVisible();
  for (const [width, height] of [[320,568],[375,812],[768,1024],[1366,768],[1920,1080],[2560,1440]]) {
    await page.setViewportSize({ width, height });
    await expect(page.getByLabel('Type command')).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  }
  const result = await new AxeBuilder({ page }).analyze();
  expect(result.violations.filter(v => ['serious', 'critical'].includes(v.impact))
    .map(v => [v.id, v.nodes.map(n => n.target)])).toEqual([]);
});
