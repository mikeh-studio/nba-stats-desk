import { test, expect } from '@playwright/test';
import fs from 'node:fs';

const cases = JSON.parse(fs.readFileSync('tests/fixtures/ask/cases.json','utf8')).cases;
async function prepare(page, id) {
  const scenario = cases.find(c => c.id === id);
  // Tag fixture inputs and select the archive. All responses come from the real app.
  await page.route('**/api/agent/ask**', async route => {
    const request = route.request();
    const body = request.postDataJSON();
    const index = scenario.turns.findIndex(t => t.question === body.question);
    await route.continue({url: new URL('/api/agent/' + (request.url().includes('/stream')?'ask/stream':'ask') + '?season=2024-25',request.url()).href,
      postData: JSON.stringify(body),
      headers:{...request.headers(),'X-Evaluation-Case':id,'X-Evaluation-Turn':String(Math.max(0,index))}});
  });
  await page.goto('/ask');
  return scenario;
}
async function submit(page, question) {
  await page.locator('[data-agent-question]').fill(question);
  const response = page.waitForResponse(r => r.url().includes('/api/agent/ask/stream'));
  await page.locator('[data-agent-submit]').click();
  expect((await response).status()).toBe(200);
  await expect(page.locator('[data-agent-submit]')).toBeEnabled();
}

test('publication clarification, saved retry and dated profile keep one release', async ({page}) => {
  const publicationId = 'pub_0123456789abcdef';
  const question = 'Example total points from 2026-11-01 to 2026-11-01';
  const scope = {
    season: '2026-27', season_type: 'Regular Season', operation: 'summary',
    window: 'date_range', window_start: '2026-11-01', window_end: '2026-11-01',
    player_id: 202,
  };
  const requests = [];
  await page.route('**/api/agent/ask/stream**', async route => {
    const request = route.request().postDataJSON();
    requests.push(request);
    const chosen = Boolean(request.selected_player_id);
    const common = {
      conversation_id: request.conversation_id,
      request_id: `request-${requests.length}`,
      publication_id: publicationId,
      source_coverage: {season: '2026-27', first: '2026-10-20', last: '2026-11-17'},
    };
    const payload = chosen && requests.length === 2 ? {
      conversation_id: common.conversation_id,
      request_id: common.request_id,
      status: 'publication_unavailable',
      answer: 'The original publication is unavailable.',
      publication_retry: {
        publication_id: publicationId, player_id: 202, player_name: 'Riley Example',
      },
    } : chosen ? {
      ...common, status: 'ok', answer: 'Riley Example scored 5 points.',
      player_profile: {
        player: {player_id: 202, player_name: 'Riley Example'}, profile_url: '/players/202',
      },
      semantic_evidence: {scope},
    } : {
      ...common, status: 'clarification_required', answer: 'Choose the intended player.',
      clarification_question: question,
      clarification_options: [
        {player_id: 101, player_name: 'Taylor Example'},
        {player_id: 202, player_name: 'Riley Example'},
      ],
    };
    await route.fulfill({
      contentType: 'text/event-stream',
      body: `event: final\ndata: ${JSON.stringify({payload})}\n\n`,
    });
  });

  await page.goto('/ask');
  await submit(page, question);
  await page.reload();
  await page.getByRole('button', {name: 'Riley Example'}).click();
  await expect(page.getByText('The original publication is unavailable.')).toBeVisible();
  await page.reload();
  await page.getByRole('button', {name: 'Run this question again'}).click();
  const profile = page.getByRole('link', {name: 'Open profile', exact: true});
  const expected = `/players/202?season=2026-27&publication_id=${publicationId}&first=2026-11-01&last=2026-11-01`;
  await expect(profile).toHaveAttribute('href', expected);
  for (const request of requests.slice(1)) {
    expect(request).toMatchObject({
      question,
      selected_player_id: 202,
      previous_context: {question, publication_id: publicationId},
    });
  }
  expect(requests).toHaveLength(3);
  await page.reload();
  await expect(profile).toHaveAttribute('href', expected);
});

test('older saved retries recover choices from the clarification after reload', async ({page}) => {
  const publicationId = 'pub_0123456789abcdef';
  const question = 'Compare Example vs Mason total points';
  const requests = [];
  await page.route('**/api/agent/ask/stream**', async route => {
    const request = route.request().postDataJSON();
    requests.push(request);
    const recovering = Boolean(request.previous_context?.restore_publication_clarification);
    const payload = {
      conversation_id: request.conversation_id,
      request_id: `legacy-${requests.length}`,
      ...(requests.length === 2 ? {
        status: 'publication_unavailable',
        answer: 'The original publication is unavailable.',
      } : {
        status: 'clarification_required',
        answer: recovering ? 'Which Mason did you mean?' : 'Please select a player.',
        publication_id: publicationId,
        clarification_question: question,
        semantic_plan: {
          choices: {example: {player_id: 101, player_name: 'Riley Example'}},
        },
        clarification_options: [
          {player_id: 202, player_name: 'Kyle Mason'},
          {player_id: 303, player_name: 'Drew Mason'},
        ],
      }),
    };
    await route.fulfill({
      contentType: 'text/event-stream',
      body: `event: final\ndata: ${JSON.stringify({payload})}\n\n`,
    });
  });
  await page.goto('/ask');
  await submit(page, question);
  await page.getByRole('button', {name: 'Kyle Mason'}).click();
  await expect(page.getByText('The original publication is unavailable.')).toBeVisible();
  await page.reload();
  await page.getByRole('button', {name: 'Run this question again'}).click();
  await expect(page.getByText('Which Mason did you mean?')).toBeVisible();
  expect(requests[2].previous_context).toEqual({
    question,
    publication_id: publicationId,
    restore_publication_clarification: true,
    publication_identity_choices: [{mention: 'example', player_id: 101, player_name: 'Riley Example'}],
  });
  expect(requests[2].selected_player_id).toBeUndefined();
});

for (const width of [1280, 390]) {
  test(`insight overview connects peer context and non-scoring production at ${width}px`, async ({page}, testInfo) => {
    await page.setViewportSize({width, height:900});
    const scenario = await prepare(page, 'balanced_overview');
    await submit(page, scenario.turns[0].question);
    const prose = page.locator('.overall-copy');
    await expect(prose).toContainText('2.5 assists per game');
    await expect(prose).toContainText('2.0 turnovers per game');
    await expect(page.locator('.overview-scope')).toContainText('6 regular-season appearances');
    await expect(prose.locator('p').first()).not.toContainText('This assessment covers');
    await expect(prose).not.toContainText('exceeded');
    await expect(prose).not.toContainText('positioning and assignments');
    await expect(prose).not.toContainText('highest-scoring game');
    await expect(page.locator('.takeaway-card')).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({path:testInfo.outputPath(`balanced-overview-${width}.png`), fullPage:true});
    // Frozen saved prose stays intact; an explicit new question gets new prose.
    await page.evaluate(() => {
      const key = 'askChatHistory:v1';
      const history = JSON.parse(localStorage.getItem(key));
      const payload = history.conversations[0].turns[0].payload;
      payload.semantic_evidence.summary_paragraphs = ['Saved scoring-only assessment.'];
      payload.answer = 'Saved scoring-only assessment.';
      localStorage.setItem(key, JSON.stringify(history));
    });
    await page.reload();
    await expect(prose).toContainText('Saved scoring-only assessment.');
    await expect(prose).not.toContainText('2.5 assists');
    await page.locator('[data-agent-new-chat]').click();
    await submit(page, scenario.turns[0].question);
    await expect(prose).toContainText('2.5 assists per game');
    await expect(prose).toContainText('2.0 turnovers per game');
    await expect(page.locator('.overview-scope')).toContainText('6 regular-season appearances');
    await expect(prose.locator('p').first()).not.toContainText('This assessment covers');
  });
}

test('non-scoring wording selects creation chart and omits generic limitations', async ({page}) => {
  const scenario = await prepare(page, 'balanced_non_scoring');
  await submit(page, scenario.turns[0].question);
  await expect(page.locator('.overall-copy')).toContainText('2.5 assists per game');
  await expect(page.locator('.overall-copy')).toContainText('2.0 turnovers per game');
  await expect(page.locator('.overall-copy')).not.toContainText('exceeded');
  await expect(page.locator('.overall-copy')).not.toContainText(/Screens|secondary assists|overall defensive impact/);
  await expect(page.locator('.overall-copy')).not.toContainText('True shooting');
  await expect(page.locator('[data-chart-key="ast"]')).toHaveAttribute('aria-pressed', 'true');
});

test('comparison hides unavailable impact in fresh and legacy saved analyses', async ({page}, testInfo) => {
  const c = await prepare(page, 'two_player');
  await submit(page, c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('Playing time');
  await expect(page.locator('[data-agent-answer] .result-verdict')).toContainText('do not establish an overall winner');
  await expect(page.locator('[data-agent-tables] .h2h-boxplot')).toHaveCount(10);
  await expect(page.locator('[data-agent-answer]')).not.toContainText(/Win Shares|possession|winning-impact metrics/i);
  await expect(page.locator('.comparison-impact')).toHaveCount(0);
  await expect(page.locator('[data-comparison-metric="impact"]')).toHaveCount(0);
  await page.evaluate(() => {
    const key = 'askChatHistory:v1';
    const history = JSON.parse(localStorage.getItem(key));
    const payload = history.conversations[0].turns[0].payload;
    const old = 'These category differences do not establish an overall winner. Win Shares and possession-based on/off ratings are unavailable in the governed source, so total versus per-minute winning contribution cannot yet be assessed.';
    payload.semantic_evidence.paragraphs.push(old);
    payload.semantic_evidence.impact = [{key:'ws', label:'Win Shares', left:null, right:null, reason:'Win Shares source not connected'}];
    payload.assumptions.push('Win Shares and on/off possession data are not connected. Raw plus/minus is not substituted for net rating. No illustrative values are used.');
    localStorage.setItem(key, JSON.stringify(history));
  });
  await page.reload();
  await expect(page.locator('[data-agent-tables] .h2h-boxplot')).toHaveCount(10);
  await expect(page.locator('[data-agent-answer]')).not.toContainText(/Win Shares|possession|winning-impact metrics/i);
  await expect(page.locator('.comparison-impact')).toHaveCount(0);
  await expect(page.locator('[data-agent-sources]')).not.toContainText(/Win Shares|possession/i);
  // The saved result uses its original game summaries without replaying a request.
  await page.locator('.h2h-plot-trigger').first().hover();
  await expect(page.locator('.h2h-plot-tooltip').first()).toBeVisible();
  await expect(page.locator('.h2h-plot-tooltip').first().locator('dt')).toHaveText(['Med','Min','Max','Q1','Q3']);
  expect(await page.locator('[data-agent-tables]').evaluate(el=>el.uiClaimReport.errors)).toEqual([]);
  // The head-to-head replaces the per-stat chart; every core stat stays visible.
  await expect(page.locator('[data-agent-chart-card]')).toBeHidden();
  await expect(page.locator('.h2h-table tbody tr')).toHaveCount(5);
  await page.screenshot({path:testInfo.outputPath('comparison-available-metrics.png'),fullPage:true});
});

for (const width of [1280,390]) {
  test(`additional comparison sections show actual endpoint values at ${width}px`, async ({page},testInfo) => {
    await page.setViewportSize({width,height:900});
    const c=await prepare(page,'two_player');
    await submit(page,c.turns[0].question);
    const shooting=page.locator('[data-comparison-section="shooting_efficiency"]');
    await expect(shooting).toContainText('TS%');
    await expect(shooting).toContainText('percentage points');
    await expect(shooting).toContainText('6 of 6 games');
    const security=page.locator('[data-comparison-section="ball_security"]');
    await expect(security).toContainText('Turnovers');
    const rates=page.locator('[data-comparison-section="per36_production"]');
    await expect(rates).toContainText('Points per 36 minutes');
    await expect(rates).toContainText('15.0');
    await expect(rates).toContainText('Blair Sample is higher by 9.00 per 36 minutes');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
    await page.reload();
    await expect(rates).toContainText('15.0');
    await page.screenshot({path:testInfo.outputPath(`comparison-expanded-${width}.png`),fullPage:true});
  });
}

test('changed settings create separate analyses and follow-ups belong to the selected tab', async ({page}, testInfo) => {
  const c = await prepare(page, 'follow_baseline');
  const posts = [];
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().includes('/api/agent/ask/stream'))
      posts.push(request.postDataJSON());
  });
  await submit(page, c.turns[0].question);
  const firstId = posts[0].conversation_id;
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
  await expect(page.locator('.agent-turn-question').first()).toHaveText(c.turns[0].question);
  await expect(page.locator('[data-agent-question]')).toHaveValue('');
  await expect(page.locator('[data-ask-composer]')).toHaveAttribute('data-composer-mode', 'followup');
  const originalModel = await page.locator('[data-agent-model]').inputValue();
  const models = await page.locator('[data-agent-model] option').evaluateAll(
    options => options.map(option => option.value));
  await page.locator('[data-agent-new-chat]').click();
  await expect(page.locator('[data-ask-composer]')).toHaveAttribute('data-composer-mode', 'new');
  await page.locator('.ask-settings summary').click();
  await page.locator('[data-agent-model]').selectOption(models.find(value => value !== originalModel));
  await submit(page, c.turns[0].question);
  const secondId = posts[1].conversation_id;
  expect(secondId).not.toBe(firstId);
  expect(posts[1].previous_context).toBeUndefined();
  await expect(page.locator('[data-chat-tabs] [role=tab]')).toHaveCount(2);
  await expect(page.locator('[data-agent-answer] .agent-turn')).toHaveCount(1);
  await page.locator(`[data-chat-id="${firstId}"]`).click();
  await expect(page.locator('[data-agent-model]')).toHaveValue(originalModel);
  await expect(page.locator('[data-ask-composer]')).toHaveAttribute('data-composer-mode', 'followup');
  await page.locator('[data-agent-question]').fill(c.turns[1].question);
  await page.locator('[data-agent-submit]').click();
  await expect(page.locator('[data-agent-submit]')).toBeEnabled();
  expect(posts[2].conversation_id).toBe(firstId);
  expect(posts[2].previous_context).toBeDefined();
  await expect(page.locator('[data-agent-tables]').last()).toContainText('3.8 per game');
  await expect(page.locator('[data-agent-answer] .agent-turn')).toHaveCount(2);
  await expect(page.locator('#chat-turn, [data-turn-navigation]')).toHaveCount(0);
  await page.locator('[data-agent-submit]').click();
  await expect(page.locator('[data-agent-answer] .agent-turn')).toHaveCount(2);
  expect(posts).toHaveLength(3);
  await expect(page.locator('[data-chat-tabs] [role=tab]')).toHaveCount(2);
  await page.locator(`[data-chat-id="${secondId}"]`).click();
  await expect(page.locator('[data-agent-answer] .agent-turn')).toHaveCount(1);
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
  await page.reload();
  await expect(page.locator(`[data-chat-id="${secondId}"]`)).toHaveAttribute('aria-selected', 'true');
  await page.locator(`[data-chat-id="${firstId}"]`).click();
  await expect(page.locator('[data-agent-tables]').last()).toContainText('3.8 per game');
  await expect(page.locator('[data-agent-answer] .agent-turn')).toHaveCount(2);
  await page.screenshot({path:testInfo.outputPath('separate-analyses.png'), fullPage:true});
});

for (const width of [1280, 390, 320]) {
  test(`revised header and composer layout works at ${width}px`, async ({page}, testInfo) => {
    await page.setViewportSize({width, height:900});
    const c = await prepare(page, 'baseline_points');
    await expect(page.locator('[data-agent-status]')).toBeHidden();
    await expect(page.locator('[data-ask-composer]')).toHaveAttribute('data-composer-mode', 'new');
    const emptyBox = await page.locator('[data-agent-empty]').boundingBox();
    const emptyQueryBox = await page.locator('[data-ask-composer]').boundingBox();
    expect(emptyBox.y + emptyBox.height).toBeLessThanOrEqual(emptyQueryBox.y + 1);
    await submit(page, c.turns[0].question);
    // Players open from the header search; Performance only shows in publication mode.
    await expect(page.locator('.nav-tabs a')).toHaveCount(2);
    await expect(page.locator('.nav-tabs a')).toHaveText(['ASK', 'COMPS']);
    const brand = await page.locator('.brand-lockup').boundingBox();
    const search = await page.locator('.nav-player-search').boundingBox();
    const tabs = await page.locator('.chat-tab-strip').boundingBox();
    const answerCard = await page.locator('[data-agent-answer-card]').boundingBox();
    const query = await page.locator('[data-ask-composer]').boundingBox();
    expect(tabs.y + tabs.height).toBeLessThanOrEqual(answerCard.y + 1);
    expect(answerCard.y + answerCard.height).toBeLessThanOrEqual(query.y + 1);
    if (width > 720) { expect(search.x).toBeGreaterThan(brand.x + brand.width); expect(Math.abs(search.y - brand.y)).toBeLessThan(20); }
    else expect(search.y).toBeGreaterThanOrEqual(brand.y + brand.height);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.locator('[data-chat-more]').click();
    await expect(page.locator('[data-chat-history]')).toBeVisible();
    await page.locator('[data-history-back]').click();
    await expect(page.locator('[data-agent-form]')).toBeVisible();
    await page.screenshot({path:testInfo.outputPath(`ask-layout-${width}.png`), fullPage:true});
    // Search uses the existing real fixture endpoint and profile navigation.
    const response = page.waitForResponse(r => r.url().includes('/api/players/search'));
    await page.locator('[data-player-search-input]').fill('Avery');
    expect((await response).status()).toBe(200);
    const result = page.locator('[data-player-search-results] [data-player-id]').first();
    await expect(result).toBeVisible();
    const playerId = await result.getAttribute('data-player-id');
    await result.click();
    await expect(page).toHaveURL(new RegExp(`/players/${playerId}`));
    await expect(page.locator('.nav-player-search')).toBeVisible();
  });
}

test('streamed baseline displays verified values, chart and evidence', async ({page}) => {
  const c = await prepare(page,'baseline_points');
  await submit(page,c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('Player minus league: -6.7');
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
  await expect(page.locator('[data-agent-tables]')).toContainText('18');
  await expect(page.locator('[data-agent-charts] svg').first()).toBeVisible();
});

test('follow-up changes metric while preserving league comparison and saved context', async ({page}) => {
  const c = await prepare(page,'follow_baseline');
  await submit(page,c.turns[0].question);
  expect((await page.request.post("/__eval/reset-conversations")).ok()).toBe(true);
  await page.reload();
  await expect(page.locator('[data-agent-answer]')).toContainText('Player minus league: -6.7');
  await page.locator('[data-agent-question]').fill(c.turns[1].question);
  await page.locator('[data-agent-submit]').click();
  await expect(page.locator('[data-agent-tables]').last()).toContainText('3.8 per game');
  await expect(page.locator('[data-agent-answer]')).toContainText('2.5 per game');
});

test('clarification and unsupported requests do not display substitute numbers', async ({page}) => {
  const c=await prepare(page,'missing_threshold');
  await submit(page,c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('attempt threshold');
  await expect(page.locator('[data-agent-tables] table')).toHaveCount(0);
});

test('similarity renders publication values at a narrow viewport', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const c=await prepare(page,'similarity');
  await submit(page,c.turns[0].question);
  await expect(page.locator('[data-agent-tables]')).toContainText('Blair Sample');
  await expect(page.locator('[data-agent-tables]')).toContainText('0.8000');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});

test('recent statistical comparison shows assumptions and actual last-five values', async ({page}) => {
  const c = await prepare(page,'recent_similarity_default');
  await submit(page,c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('Since you did not specify metrics');
  await expect(page.locator('[data-agent-answer]')).toContainText('last 5 recorded');
  await expect(page.locator('[data-agent-tables]')).toContainText('Statistical Profile Similarity');
  await expect(page.locator('[data-agent-tables]')).toContainText('Blair Sample');
  await expect(page.locator('[data-agent-tables]')).toContainText('6.0');
});

test('methodology page explains the feature set, scoring and model selection', async ({page}) => {
  await page.goto('/similarity-methodology');
  await expect(page.getByRole('heading',{name:'Statistical Profile Similarity',exact:true})).toBeVisible();
  await expect(page.getByText('Inspect all 22 configured input fields')).toBeVisible();
  await expect(page.getByRole('heading',{name:'Why these grouping models?'})).toBeVisible();
  await expect(page.getByText('55% normalized silhouette score, 25% group balance and 20% assigned-player coverage')).toBeVisible();
  await page.getByRole('link',{name:'Explore player comps'}).click();
  await expect(page.getByRole('heading',{name:'Player Comps',exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'Features, weights and models explained'})).toBeVisible();
});

test('known nonparticipation is explained without fabricated Finals statistics', async ({page}) => {
  const c = await prepare(page,'finals_known_nonparticipant');
  await submit(page,c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('did not participate');
  await expect(page.locator('[data-agent-answer] a')).toHaveAttribute('href','https://www.nba.com/game/gsw-vs-phx-0052500211');
  await expect(page.locator('[data-agent-tables] table')).toHaveCount(0);
});

test('availability shows verified groups, source exclusions and metric follow-up', async ({page}) => {
  const c = await prepare(page, 'availability_followup');
  await submit(page, c.turns[0].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('3 appearances');
  await expect(page.locator('[data-agent-answer]')).toContainText('1 other focal appearances were excluded');
  await expect(page.locator('[data-agent-tables]')).toContainText('Blair Sample did not play');
  await expect(page.locator('[data-agent-tables]')).toContainText('6.0');
  await page.locator('[data-agent-question]').fill(c.turns[1].question);
  await page.locator('[data-agent-submit]').click();
  await expect(page.locator('[data-agent-answer]')).toContainText('3.0 AST');
  await expect(page.locator('[data-agent-charts] svg').first()).toBeVisible();
});

test('research displays populated filtered values and explicit player override', async ({page}) => {
  const c = await prepare(page, 'context_research_player_override');
  await submit(page, c.turns[0].question);
  await expect(page.locator('[data-agent-tables]')).toContainText('Research breakdown');
  await expect(page.locator('[data-agent-tables]')).toContainText('Avery Example');
  // Legacy research responses have no qualifying status/context for the
  // follow-up composer. A new subject remains available through the top bar.
  await expect(page.locator('[data-followup-section]')).toBeHidden();
  await submit(page, c.turns[1].question);
  await expect(page.locator('[data-agent-answer]')).toContainText('Blair Sample');
  await expect(page.locator('[data-agent-tables]').last()).toContainText('13');
});

test('published study shows estimates and uncertainty without claiming significance', async ({page}) => {
  const c = await prepare(page, 'research_published_study');
  await submit(page, c.turns[0].question);
  await expect(page.locator('[data-agent-tables]')).toContainText('+1.50');
  await expect(page.locator('[data-agent-tables]')).toContainText('-2.00 to +5.00');
  await expect(page.locator('[data-agent-answer]')).toContainText('no validated statistical-significance or causal claim');
});

// UI fault injection follows a populated answer from the real offline endpoint.
// It verifies client recovery/replay behavior; server saturation and disconnect
// lifetimes are covered separately by controlled transport/API tests.
for (const fault of ['busy', 'conversation-busy', 'partial-error', 'network-before-events']) {
  test(`populated chat survives ${fault} without replay and allows explicit retry`, async ({page}, testInfo) => {
    const c = await prepare(page, 'baseline_points');
    await submit(page, c.turns[0].question);
    await expect(page.locator('[data-agent-tables]').first()).toContainText('11.7 per game');
    const storedTurns = () => page.evaluate(() => {
      const history = JSON.parse(localStorage.getItem('askChatHistory:v1') || '{}');
      return (history.conversations || []).flatMap(chat => chat.turns || []).length;
    });
    const before = await storedTurns();
    const posts = [];
    page.on('request', request => {
      if (request.method() === 'POST' && /\/api\/agent\/ask(?:\/stream)?(?:\?|$)/.test(request.url())) posts.push(request.url());
    });
    let inject = true;
    await page.route('**/api/agent/ask**', async route => {
      if (!inject) return route.fallback();
      inject = false;
      if (fault === 'network-before-events') return route.abort('connectionfailed');
      if (fault === 'conversation-busy') return route.fulfill({status:409, contentType:'application/json', body:JSON.stringify({detail:'This conversation already has a request in progress. Wait for it to finish.'})});
      if (fault === 'busy') return route.fulfill({status:503, contentType:'application/json', body:JSON.stringify({detail:'Ask NBA Stats is busy. Try again shortly.'})});
      return route.fulfill({status:200, contentType:'text/event-stream', body:
        'event: answer_delta\ndata: {"delta":"Incomplete injected answer"}\n\n' +
        'event: error\ndata: {"detail":"Injected generation failure"}\n\n'});
    });
    await page.locator('[data-agent-question]').fill(c.turns[0].question);
    await page.locator('[data-agent-submit]').click();
    const detail = fault === 'busy' ? 'Ask NBA Stats is busy.' : fault === 'conversation-busy' ? 'This conversation already has a request in progress.' : fault === 'partial-error' ? 'Injected generation failure' : 'The request may still be finishing on the server.';
    await expect(page.locator('[data-agent-answer]')).toContainText(detail);
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('[data-agent-question]')).toHaveValue(c.turns[0].question);
    await expect(page.locator('[data-agent-tables]').first()).toContainText('11.7 per game');
    expect(await storedTurns()).toBe(before);
    expect(posts).toHaveLength(1);
    expect(posts[0]).toContain('/api/agent/ask/stream');
    await page.screenshot({path:testInfo.outputPath(`${fault}-populated.png`), fullPage:true});
    await page.locator('[data-agent-submit]').click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect.poll(storedTurns).toBe(before + 1);
    expect(posts).toHaveLength(2);
    expect(posts.every(url => url.includes('/api/agent/ask/stream'))).toBe(true);
    await expect(page.locator('[data-agent-tables]').last()).toContainText('11.7 per game');
  });
}

test('overview shows eleven metrics, sample evidence, balanced takeaways and expandable details', async ({page}) => {
  await prepare(page,'baseline_points');
  await submit(page,'How did Avery Example perform in the 2024-25 regular season?');
  const table = page.locator('[data-agent-tables] > .table-scroll table');
  await expect(table.locator('tbody tr')).toHaveCount(11);
    expect(await table.locator('tbody tr').evaluateAll(rows=>rows.slice(-3).map(r=>r.dataset.metricKey))).toEqual(['fg_pct','ft_pct','ts_pct']);
  await expect(page.getByRole('heading',{name:'Key takeaways',exact:true})).toBeVisible();
  await expect(table).toContainText('3PM');
  const samples=page.locator('[data-sample-details]');
  await samples.locator('summary').click();
  await expect(samples).toContainText('attempts');
  await expect(samples).toContainText('valid appearances');
  await samples.locator('summary').click();
  await expect(table.locator('[data-overview-average]').first()).toHaveAttribute('title', /appearance|valid/i);
  const details=page.locator('[data-additional-metrics]');
  await expect(details).not.toHaveAttribute('open','');
  await details.locator('summary').click();
  await expect(details.locator('table')).toBeVisible();
  expect(Math.abs((await table.boundingBox()).x - (await details.locator('table').boundingBox()).x)).toBeLessThanOrEqual(1);
  await expect(details).toContainText('PTS/36');
  await expect(details.locator('td[aria-label*="per 36 minutes"]').first()).toBeVisible();
  await page.reload();
  await expect(table.locator('tbody tr')).toHaveCount(11);
    expect(await table.locator('tbody tr').evaluateAll(rows=>rows.slice(-3).map(r=>r.dataset.metricKey))).toEqual(['fg_pct','ft_pct','ts_pct']);
});

test('focused scoring retains 3PM and nine metrics at a narrow viewport', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await prepare(page,'baseline_points');
  await submit(page,'How did Avery Example perform in scoring in the 2024-25 regular season?');
  const table=page.locator('[data-agent-tables] > .table-scroll table');
  await expect(table.locator('tbody tr')).toHaveCount(9);
  await expect(table).toContainText('3PM');
  const samples=page.locator('[data-sample-details]');
  await samples.locator('summary').click();
  await expect(samples).toContainText('Shooting ranks use provisional minimums');
  await samples.locator('summary').click();
  await expect(table.locator('[data-overview-average]').first()).toHaveAttribute('title', /appearance|valid/i);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});


test('compact overview has visible Key Takeaways and a short eleven-row table', async ({page}) => {
  await prepare(page,'baseline_points');
  await submit(page,'How did Avery Example perform in the 2024-25 regular season?');
  const table=page.locator('table.compact-metrics').first();
  await expect(table.locator('tbody tr')).toHaveCount(11);
    expect(await table.locator('tbody tr').evaluateAll(rows=>rows.slice(-3).map(r=>r.dataset.metricKey))).toEqual(['fg_pct','ft_pct','ts_pct']);
  expect((await table.boundingBox()).height).toBeLessThan(500);
  await expect(table.locator('thead th')).toHaveText(['Stat','Average','League %']);
  await expect(page.getByRole('heading',{name:'Key takeaways',exact:true})).toBeVisible();
  const items=page.locator('.result-takeaways .takeaway-card');
  expect(await items.count()).toBeGreaterThan(0);expect(await items.count()).toBeLessThanOrEqual(3);
  await expect(items.first().locator('p')).toBeVisible();
  await expect(page.locator('.result-takeaways details')).toHaveCount(0);
});


for (const width of [1280,390]) {
  test(`calendar overview stays compact and TS help works at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:900});
    await prepare(page,'baseline_points');
    await submit(page,'How did Avery Example perform in April 2025?');
    const table=page.locator('table.compact-metrics').first();
    await expect(table.locator('tbody tr')).toHaveCount(11);
    expect(await table.locator('tbody tr').evaluateAll(rows=>rows.slice(-3).map(r=>r.dataset.metricKey))).toEqual(['fg_pct','ft_pct','ts_pct']);
    expect((await table.boundingBox()).height).toBeLessThan(500);
    await expect(table.locator('tbody th abbr').first()).toHaveText('PTS');
    const chart=page.locator('[data-overview-chart]');
    await expect(chart).toHaveAttribute('open','');
    await expect(chart.locator('summary')).toContainText('Performance over time');
    await expect(page.locator('.chart-header')).toContainText('Game-by-game');
    await expect(page.locator('[data-chart-key]')).toHaveCount(7);
    await page.locator('[data-chart-key="reb"]').click();
    await expect(page.locator('.chart-header')).toContainText('REB · Game-by-game');
    const svg=page.locator('.overview-chart svg');
    expect((await svg.boundingBox()).width).toBeLessThanOrEqual((await page.locator('.overview-chart').boundingBox()).width + 1);
    expect(await svg.locator('.agent-date-label').evaluateAll(nodes => nodes.every((node,index) => index === 0 || node.getBoundingClientRect().left >= nodes[index-1].getBoundingClientRect().right + 2))).toBe(true);
    const points=page.locator('[data-agent-charts] .agent-point');
    await expect(points.first()).toHaveAttribute('aria-label',/^2025-04-/);
    const help=table.getByRole('button',{name:'TS%: True shooting percentage calculation'});
    await help.focus();
    const tooltip=table.getByRole('tooltip');
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText('100 × SUM(PTS)');
    await expect(tooltip).toContainText('valid games');
    const rect=await tooltip.boundingBox();
    expect(rect.x).toBeGreaterThanOrEqual(0);expect(rect.x+rect.width).toBeLessThanOrEqual(width);
    expect((await table.boundingBox()).height).toBeLessThan(500);
    await help.press('Escape');
    await expect(tooltip).not.toBeVisible();
    await help.click();await expect(tooltip).toBeVisible();
    await help.click();await expect(tooltip).not.toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
    await page.reload();
    await expect(chart.locator('summary')).toContainText('Performance over time');
    await expect(chart).toHaveAttribute('open','');
    await expect(page.locator('.chart-header')).toBeVisible();
  });
}

test('dated week remains daily while a season remains monthly',async ({page})=>{
  await prepare(page,'baseline_points');
  await submit(page,'How did Avery Example perform week of 2025-04-14?');
  await expect(page.locator('[data-overview-chart]')).toHaveAttribute('open','');
  await expect(page.locator('.chart-header')).toContainText('Game-by-game');
  await expect(page.locator('[data-agent-charts] .agent-point').first()).toHaveAttribute('aria-label',/^2025-04-14/);
  await page.reload();
  await page.getByRole('button',{name:'New chat',exact:true}).click();
  await submit(page,'How did Avery Example perform in the 2024-25 regular season?');
  await expect(page.locator('[data-overview-chart]')).toHaveAttribute('open','');
  await expect(page.locator('.chart-header')).toContainText('Monthly average');
  await expect(page.locator('.overview-period-result')).toContainText(/2025-04 · 6 \/ 6 games/i);
  await expect(page.locator('.overview-chart svg')).toHaveCount(0);
  await page.locator('[data-chart-key="ast"]').click();
  await expect(page.locator('.chart-header')).toContainText('AST · Monthly average');
  await expect(page.locator('.overview-period-result')).toContainText(/assists per game/i);
});


for (const width of [1280,390]) {
  test(`conversation panel matches selected design and preserves scope at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:900});
    await prepare(page,'baseline_points');
    await submit(page,'How did Avery Example perform in April 2025?');
    const panel=page.locator('[data-ask-composer]');
    await expect(panel.getByText('Follow up',{exact:true})).toBeVisible();
    await expect(panel.locator('.followup-eyebrow, h2')).toHaveCount(0);
    await expect(panel.locator('[data-followup-context]')).toContainText('Avery Example');
    await expect(panel.locator('[data-followup-context]')).toContainText('Apr 1, 2025');
    const styles=await panel.locator('.question-composer').evaluate(el=>({radius:getComputedStyle(el).borderRadius}));
    expect(styles.radius).toBe('14px');
    expect((await panel.boundingBox()).height).toBeLessThan(width===390 ? 400 : 310);
    expect((await panel.locator('textarea').boundingBox()).height).toBeLessThanOrEqual(61);
    await panel.getByRole('button',{name:'Review scoring in these dates',exact:true}).click();
    await expect(panel.locator('textarea')).toHaveValue(/2025-04-01 through 2025-04-30/);
    await expect(panel.locator('textarea')).toBeFocused();
    await panel.locator('textarea').press('Shift+Enter');
    expect(await panel.locator('textarea').inputValue()).toContain('\n');
    await panel.locator('textarea').fill('How did Avery Example perform week of 2025-04-14?');
    await panel.locator('textarea').press('Enter');
    await expect(panel.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('[data-agent-answer]').last()).toContainText('Avery Example');
    await expect(panel.locator('[data-followup-context]')).toContainText('Apr 14, 2025');
    await expect(panel.locator('[data-followup-context]')).toContainText('Apr 20, 2025');
    await expect(page.locator('.chart-header').last()).toContainText('Game-by-game');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
    await page.reload();
    await expect(panel.locator('h2')).toHaveCount(0);
    await expect(panel.locator('[data-followup-context]')).toContainText('Apr 14, 2025');
  });
}


for (const width of [1280,390]) {
  test(`natural time defaults answer and period correction works at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:900});
    await prepare(page,'baseline_points');
    await submit(page,'How did Avery Example played last year as of 2025-10-12?');
    await expect(page.locator('[data-agent-answer]')).toContainText('last completed NBA season (2024-25)');
    await expect(page.getByRole('heading',{name:'Key takeaways',exact:true}).first()).toBeVisible();
    await expect(page.locator('table.compact-metrics').first().locator('tbody tr')).toHaveCount(11);
    await page.locator('.scope-assumption summary').click();
    await page.getByRole('button',{name:'Past 12 months',exact:true}).click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('[data-agent-answer]')).not.toContainText('Please specify a date range');
    await expect(page.locator('.agent-turn')).toHaveCount(2);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.reload();
    await expect(page.locator('.scope-assumption').first()).toContainText('2024-25');
  });
}


for (const width of [1280,390]) {
  test(`metric drawer has peer/game views, keyboard dismissal and compact layout at ${width}px`, async ({page})=>{
    await page.setViewportSize({width,height:900});
    await prepare(page,'baseline_points');
    await submit(page,'How did Avery Example perform in April 2025?');
    let requests=0; page.on('request',r=>{if(r.method()==='POST' && r.url().includes('/api/agent/ask'))requests++;});
    const chart = page.locator('[data-overview-chart]').first();
    await expect(chart).toHaveAttribute('open','');
    await chart.locator('[data-chart-key="ast"]').click();
    const table=page.locator('table.compact-metrics').first(), height=(await table.boundingBox()).height;
    const trigger=page.getByRole('button',{name:/^PTS distribution:/}).first();
    await expect(trigger).toHaveAccessibleName(/PTS distribution: \d+(?:st|nd|rd|th) percentile/);
    await trigger.click();
    const drawer=page.getByRole('dialog');
    await expect(drawer).toBeVisible();expect(await drawer.evaluate(d=>d.uiClaimReport.status)).toBe('incomplete');await expect(drawer).toContainText('Among players');await expect(drawer).toContainText('League median');
    const activeBackground=await drawer.getByRole('button',{name:'Among players',exact:true}).evaluate(el=>getComputedStyle(el).backgroundColor);
    expect(activeBackground).not.toBe(await drawer.getByRole('button',{name:'Across games',exact:true}).evaluate(el=>getComputedStyle(el).backgroundColor));
    await page.screenshot({path:`reports/ask-harness/browser-artifacts/drawer-${width}-among.png`});
    await page.keyboard.press('Shift+Tab');expect(await drawer.evaluate(d=>d.contains(document.activeElement))).toBe(true);
    const rect=await drawer.boundingBox();expect(rect.width).toBeLessThanOrEqual(width);expect(rect.height).toBeLessThanOrEqual(900);
    await drawer.getByRole('button',{name:'Across games',exact:true}).click();
    await expect(drawer).toContainText('Game median');await expect(drawer.locator('circle')).not.toHaveCount(0);
    await drawer.locator('circle').first().focus();await expect(drawer.locator('circle').first()).toBeFocused();
    await expect(drawer.locator('[data-game-point-info]')).not.toHaveText('Hover, tap or focus a dot for game details.');
    await drawer.getByRole('combobox',{name:'Review a game'}).selectOption('0');await expect(drawer.locator('circle').first()).toBeFocused();
    expect(await drawer.getByRole('button',{name:'Across games',exact:true}).evaluate(el=>getComputedStyle(el).backgroundColor)).toBe(activeBackground);
    await page.screenshot({path:`reports/ask-harness/browser-artifacts/drawer-${width}-games.png`});
    await page.keyboard.press('Escape');await expect(drawer).not.toBeVisible();await expect(trigger).toBeFocused();
    expect((await table.boundingBox()).height).toBeCloseTo(height,1);expect(requests).toBe(0);
    await page.getByRole('button',{name:/^FT% distribution:/}).first().click();
    await expect(drawer).toContainText(/Not included in the qualified cohort|no marker comparison is shown/);
    await drawer.getByRole('button',{name:'Close metric details',exact:true}).click();await expect(drawer).not.toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
    await page.reload();await page.getByRole('button',{name:/^PTS distribution:/}).first().click();await expect(drawer).toBeVisible();
    await drawer.getByRole('button',{name:'Close metric details',exact:true}).click();
  });
}

for (const width of [1280, 390]) {
  for (const id of ['overview_group_recovery', 'overview_pair_recovery', 'overview_window_recovery', 'overview_prior_answer_recovery', 'overview_pending_player_recovery']) {
    test(`overview clarification recovers in the same conversation: ${id} at ${width}px`, async ({page}, testInfo) => {
      await page.setViewportSize({width, height:900});
      const c = await prepare(page, id);
      const posts = [];
      page.on('request', r => {
        if (r.method() === 'POST' && r.url().includes('/api/agent/ask/stream')) posts.push(r.postDataJSON());
      });
      // April includes 8 games totaling 56 points; the regular season has 30/6.
      const expected = id === 'overview_pending_player_recovery' ? '12.5 points per game' : id === 'overview_window_recovery' ? '7.0 points per game' : '5.0 points per game';
      await submit(page, c.turns[0].question);
      let populated = c.turns[0].checks[0].equals === 'ok' ? 1 : 0;
      await expect(page.locator('.overall-copy')).toHaveCount(populated);
      for (const turn of c.turns.slice(1)) {
        await page.locator('[data-agent-question]').fill(turn.question);
        await page.locator('[data-agent-submit]').click();
        await expect(page.locator('[data-agent-submit]')).toBeEnabled();
        if (id === 'overview_pending_player_recovery' && turn === c.turns[1]) {
          await expect(page.locator('[data-followup-redirect]')).toBeVisible();
          await page.locator('[data-followup-new-tab]').click();
          await expect(page.locator('[data-agent-submit]')).toBeEnabled();
          populated = 0;
        }
        if (turn.checks[0].equals === 'ok') populated++;
        await expect(page.locator('.overall-copy')).toHaveCount(populated);
      }
      await expect(page.locator('.overall-copy').last()).toContainText(expected);
      if (id === 'overview_pending_player_recovery') {
        await expect(page.locator('.agent-turn').last()).toContainText('Blair Sample');
        await expect(page.locator('.agent-turn').last()).not.toContainText('Avery Example');
      }
      await expect(page.locator('[data-chat-tabs] [role=tab]')).toHaveCount(id === 'overview_pending_player_recovery' ? 2 : 1);
      expect(posts).toHaveLength(c.turns.length);
      expect(new Set(posts.map(p => p.conversation_id)).size).toBe(id === 'overview_pending_player_recovery' ? 2 : 1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
      await page.reload();
      await expect(page.locator('.overall-copy').last()).toContainText(expected);
      await page.screenshot({path:testInfo.outputPath('clarification-recovered.png'), fullPage:true});
    });
  }
}

for (const width of [1280,390]) {
  test(`lost pending state without server history never revives older player at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:900});
    const c = await prepare(page,'overview_pending_player_recovery');
    await submit(page,c.turns[0].question);
    await page.locator('[data-agent-question]').fill(c.turns[1].question);
    await page.locator('[data-agent-submit]').click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('[data-followup-redirect]')).toBeVisible();
    await page.locator('[data-followup-new-tab]').click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    expect((await page.request.post('/__eval/reset-conversations')).ok()).toBe(true);
    await page.reload();
    const request = page.waitForRequest(r=>r.method()==='POST' && r.url().includes('/api/agent/ask/stream'));
    await page.locator('[data-agent-question]').fill(c.turns[2].question);
    await page.locator('[data-agent-submit]').click();
    expect((await request).postDataJSON().previous_context).toBeUndefined();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('.overall-copy')).toHaveCount(0);
    await expect(page.locator('.agent-turn').last()).toContainText('Which player');
    await expect(page.locator('.agent-turn').last()).not.toContainText('7.0 points per game');
    await page.locator('[data-agent-question]').fill('Give an overview of Blair Sample among guards in the 2024-25 regular season.');
    await page.locator('[data-agent-submit]').click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    await expect(page.locator('.overall-copy').last()).toContainText('12.5 points per game');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  });
}

for (const width of [1280, 390]) {
  test(`drafts, settings and follow-up mode persist across tabs and reloads at ${width}px`, async ({page}, testInfo) => {
    await page.setViewportSize({width, height:900});
    const c = await prepare(page, 'follow_baseline');
    const question = c.turns[0].question;
    const input = page.locator('[data-agent-question]');
    const tabs = page.locator('[data-chat-tabs] [role=tab]');
    const posts = [];
    page.on('request', request => {
      if (request.method() === 'POST' && request.url().includes('/api/agent/ask/stream'))
        posts.push(request.postDataJSON());
    });
    await submit(page, question);
    const firstId = posts[0].conversation_id;
    await expect(input).toHaveValue('');
    await expect(input).toHaveAttribute('placeholder', 'Ask about this report…');
    await expect(page.locator('[data-agent-submit]')).toHaveAccessibleName('Send follow-up');
    await page.reload();
    await expect(input).toHaveValue('');
    await expect(page.locator('[data-agent-submit]')).toHaveAccessibleName('Send follow-up');
    await page.locator('[data-agent-submit]').click();
    expect(posts).toHaveLength(1);
    await expect(tabs).toHaveCount(1);
    await expect(page.locator('.agent-turn')).toHaveCount(1);
    await expect(page.locator('#chat-turn, [data-turn-navigation]')).toHaveCount(0);
    await expect(page.locator('[data-agent-tables]').last()).toContainText('11.7 per game');
    await input.fill('Draft follow-up for first tab');
    await page.locator('.ask-settings summary').click();
    const model = page.locator('[data-agent-model]');
    const firstModel = await model.inputValue();
    const alternate = await model.locator('option').evaluateAll(options =>
      options.map(option => option.value));
    const nextModel = alternate.find(value => value !== firstModel);
    expect(nextModel).toBeTruthy();
    await page.locator('[data-agent-new-chat]').click();
    await expect(input).toHaveValue('');
    await expect(input).toHaveAttribute('placeholder', 'Ask a question…');
    await expect(page.locator('[data-agent-submit]')).toHaveAccessibleName('Ask');
    await model.selectOption(nextModel);
    await submit(page, question);
    const secondId = posts[1].conversation_id;
    expect(secondId).not.toBe(firstId);
    expect(posts[1].previous_context).toBeUndefined();
    await expect(tabs).toHaveCount(2);
    await expect(input).toHaveValue('');
    await selectSearchTab(page, firstId);
    await expect(model).toHaveValue(firstModel);
    await expect(input).toHaveValue('Draft follow-up for first tab');
    await selectSearchTab(page, secondId);
    await expect(model).toHaveValue(nextModel);
    await expect(input).toHaveValue('');
    await page.locator('[data-agent-new-chat]').click();
    await expect(input).toHaveValue('');
    await submit(page, question);
    expect(posts[2].conversation_id).not.toBe(firstId);
    expect(posts[2].conversation_id).not.toBe(secondId);
    await expect(tabs).toHaveCount(3);
    await expect(input).toHaveValue('');
    await page.screenshot({path:testInfo.outputPath('persistent-search.png'),fullPage:true});
  });
}

async function selectSearchTab(page, id) {
  const tab = page.locator(`[data-chat-id="${id}"]`);
  if (await tab.isVisible()) await tab.click();
  else {
    await page.locator('[data-chat-more]').click();
    await page.locator(`[data-history-conversation-id="${id}"]`).click();
  }
}

test('provider changes fork in a new tab even when unavailable, and retries retain the question and tab', async ({page}) => {
  const c = await prepare(page, 'baseline_points');
  const question = c.turns[0].question;
  const posts = [];
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().includes('/api/agent/ask/stream'))
      posts.push(request.postDataJSON());
  });
  await submit(page, question);
  const firstId = posts[0].conversation_id;
  await page.locator('[data-agent-new-chat]').click();
  await page.locator('.ask-settings summary').click();
  await page.locator('[data-agent-provider]').selectOption('claude');
  // The model-free public baseline now succeeds without credentials. Inject a
  // transport failure to exercise the UI's unavailable-provider retry contract.
  await page.route('**/api/agent/ask/stream', async route => {
    if (route.request().postDataJSON()?.provider === 'claude') {
      await route.fulfill({status: 200, contentType: 'text/event-stream',
        body: 'event: error\ndata: {"error":"provider_unavailable","message":"The selected provider is unavailable."}\n\n'});
    } else await route.continue();
  });
  await submit(page, question);
  const failedId = posts[1].conversation_id;
  expect(failedId).not.toBe(firstId);
  expect(posts[1].provider).toBe('claude');
  await expect(page.locator('[data-agent-question]')).toHaveValue(question);
  await submit(page, question);
  expect(posts[2].conversation_id).toBe(failedId);
  await expect(page.locator('[data-chat-tabs] [role=tab]')).toHaveCount(2);
  await page.locator(`[data-chat-id="${firstId}"]`).click();
  await expect(page.locator('[data-agent-provider]')).toHaveValue('openai');
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
  await page.locator(`[data-chat-id="${failedId}"]`).click();
  await expect(page.locator('[data-agent-provider]')).toHaveValue('claude');
  await expect(page.locator('[data-agent-question]')).toHaveValue(question);
});

test('question remains visible while an Ask request is pending', async ({page}) => {
  const c = await prepare(page, 'baseline_points');
  let release;
  let entered;
  const gate = new Promise(resolve => { release = resolve; });
  const routed = new Promise(resolve => { entered = resolve; });
  await page.route('**/api/agent/ask/stream**', async route => {
    entered();
    await gate;
    await route.fallback();
  });
  await page.locator('[data-agent-question]').fill(c.turns[0].question);
  await page.locator('[data-agent-submit]').click();
  await routed;
  await expect(page.locator('[data-agent-question]')).toHaveValue(c.turns[0].question);
  await expect(page.locator('[data-agent-submit]')).toBeDisabled();
  const status = page.locator('[data-agent-status]');
  const animation = () => status.evaluate(el => getComputedStyle(el, '::before').animationName);
  try {
    await expect(status).toBeVisible();
    expect(await status.evaluate(el => getComputedStyle(el, '::before').backgroundImage)).toContain('basketball.svg');
    expect(await animation()).toBe('ask-thinking');
    const owner = await page.getByRole('tab', {selected: true}).getAttribute('data-chat-id');
    await page.locator('[data-agent-new-chat]').click();
    await expect(status).toBeHidden();
    await selectSearchTab(page, owner);
    await expect(status).toBeVisible();
    await page.emulateMedia({reducedMotion: 'reduce'});
    expect(await animation()).toBe('none');
  } finally {
    release();
  }
  await expect(status).toBeHidden();
  await expect(page.locator('[data-agent-submit]')).toBeEnabled();
  await expect(page.locator('.agent-turn-question').first()).toHaveText(c.turns[0].question);
  await expect(page.locator('[data-agent-question]')).toHaveValue('');
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
});

for (const width of [1280, 390]) {
  test('compact follow-up clarifies scope and hands off only on click at ' + width, async ({page}, testInfo) => {
    await page.setViewportSize({width, height: 900});
    const c = await prepare(page, 'follow_baseline');
    const posts = [];
    page.on('request', request => {
      if (request.method() === 'POST' && request.url().includes('/api/agent/ask/stream'))
        posts.push(request.postDataJSON());
    });
    await submit(page, c.turns[0].question);
    const originalId = posts[0].conversation_id;
    const panel = page.locator('[data-ask-composer]');
    const input = panel.locator('[data-agent-question]');
    await expect(input).toHaveAttribute('placeholder', 'Ask about this report…');
    await expect(panel.getByRole('button', {name: 'Send follow-up', exact: true})).toBeVisible();
    await input.fill(c.turns[1].question);
    await panel.getByRole('button', {name: 'Send follow-up', exact: true}).click();
    await expect(panel.locator('[data-agent-submit]')).toBeEnabled();
    expect(posts[1].conversation_id).toBe(originalId);
    expect(posts[1].previous_context).toBeDefined();
    await expect(page.locator('.agent-turn')).toHaveCount(2);
    await expect(page.locator('[data-agent-tables]').last()).toContainText('3.8 per game');
    await input.fill('How about that situation?');
    await panel.getByRole('button', {name: 'Send follow-up', exact: true}).click();
    await expect(panel.locator('[data-followup-redirect]')).toBeVisible();
    expect(posts).toHaveLength(2);
    await input.fill('Blair Sample points per game in 2024-25');
    await expect(panel.locator('[data-followup-redirect]')).toBeHidden();
    await panel.getByRole('button', {name: 'Send follow-up', exact: true}).click();
    await expect(panel.locator('[data-followup-redirect]')).toBeVisible();
    await expect(input).toHaveValue('Blair Sample points per game in 2024-25');
    expect(posts).toHaveLength(2);
    await page.screenshot({path: testInfo.outputPath('followup-handoff.png'), fullPage: true});
    await panel.getByRole('button', {name: 'Start a separate analysis in a new tab →'}).click();
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    expect(posts).toHaveLength(3);
    expect(posts[2].conversation_id).not.toBe(originalId);
    expect(posts[2].previous_context).toBeUndefined();
    await expect(page.locator('.agent-turn-question').first()).toHaveText('Blair Sample points per game in 2024-25');
    await expect(page.locator('[data-agent-question]')).toHaveValue('Blair Sample points per game in 2024-25');
    await selectSearchTab(page, originalId);
    await expect(page.locator('.agent-turn')).toHaveCount(2);
    await expect(input).toHaveValue('Blair Sample points per game in 2024-25');
    await expect(panel.locator('[data-followup-redirect]')).toBeHidden();
    await input.fill('');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.screenshot({path: testInfo.outputPath('compact-followup.png'), fullPage: true});
  });
}

for (const width of [1280, 390, 320]) {
  test('compact question bars contain buttons and grow with text at ' + width, async ({page}, testInfo) => {
    await page.setViewportSize({width, height: 900});
    const c = await prepare(page, 'baseline_points');
    await submit(page, c.turns[0].question);
    const bar = page.locator('.question-composer');
    const input = bar.locator('textarea');
    const contained = async () => {
      const {a, b, icon} = await bar.evaluate(el => ({
        a: el.getBoundingClientRect().toJSON(),
        b: el.querySelector('button').getBoundingClientRect().toJSON(),
        icon: el.querySelector('button svg').getBoundingClientRect().toJSON(),
      }));
      expect(b.x - a.x).toBeGreaterThanOrEqual(7);
      expect(b.y - a.y).toBeGreaterThanOrEqual(7);
      // Allow subpixel layout rounding while keeping the visible inset balanced.
      expect(Math.abs(a.right - b.right - 12)).toBeLessThan(0.5);
      expect(Math.abs(a.bottom - b.bottom - 12)).toBeLessThan(0.5);
      expect(b.width).toBeCloseTo(28, 2); expect(b.height).toBeCloseTo(28, 2);
      expect(icon.x + icon.width / 2).toBeCloseTo(b.x + b.width / 2, 1);
      expect(icon.y + icon.height / 2).toBeCloseTo(b.y + b.height / 2, 1);
    };
    await input.fill('Points?');
    expect((await bar.boundingBox()).height).toBeCloseTo(52, 2);
    await contained();
    await bar.locator('button').hover();
    await expect(bar.locator('button')).toHaveCSS('transform', 'none');
    await contained();
    await page.mouse.move(0, 0);
    await input.focus();
    await page.keyboard.press('Tab');
    await expect(bar.locator('button')).toBeFocused();
    await expect(bar.locator('button')).toHaveCSS('transform', 'none');
    await contained();
    await input.fill('Explain how the points, rebounds and assists in this report changed over the season. '.repeat(5));
    expect((await bar.boundingBox()).height).toBeGreaterThan(52);
    await contained();
    expect(await input.evaluate(el => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
    await input.fill('');
    expect((await bar.boundingBox()).height).toBeCloseTo(52, 2);
    await contained();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.screenshot({path: testInfo.outputPath('compact-bars.png'), fullPage: true});
  });
}

for (const suggestionIndex of [0, 1]) {
  test('rendered backend suggestion submits in the current chat: ' + suggestionIndex, async ({page}) => {
    const c = await prepare(page, 'baseline_points');
    const posts = [];
    page.on('request', request => {
      if (request.method() === 'POST' && request.url().includes('/api/agent/ask/stream'))
        posts.push(request.postDataJSON());
    });
    await submit(page, c.turns[0].question);
    // Use the backend's actual canned wording in a saved, qualified report.
    const backendSource = fs.readFileSync('app/research_studies.py', 'utf8');
    const followups = JSON.parse(backendSource.match(/"followups": (\[[^\]]*\])/)[1]);
    await page.evaluate(followups => {
      const key = 'askChatHistory:v1';
      const saved = JSON.parse(localStorage.getItem(key));
      saved.conversations[0].turns[0].payload.followups = followups;
      localStorage.setItem(key, JSON.stringify(saved));
    }, followups);
    await page.reload();
    const suggestion = page.locator('[data-followup-suggestions] [data-agent-example]').nth(suggestionIndex);
    const text = await suggestion.getAttribute('data-agent-example');
    await suggestion.click();
    await expect(page.locator('[data-agent-question]')).toHaveValue(text);
    const response = page.waitForResponse(r => r.url().includes('/api/agent/ask/stream'));
    await page.locator('[data-agent-submit]').click();
    expect((await response).status()).toBe(200);
    await expect(page.locator('[data-agent-submit]')).toBeEnabled();
    expect(posts).toHaveLength(2);
    expect(posts[1].question).toBe(text);
    expect(posts[1].conversation_id).toBe(posts[0].conversation_id);
    expect(posts[1].previous_context).toBeDefined();
    await expect(page.locator('[data-followup-redirect]')).toBeHidden();
  });
}

test('saved unusable response hides follow-up input and a successful retry restores it', async ({page}) => {
  const c = await prepare(page, 'baseline_points');
  await submit(page, c.turns[0].question);
  await page.evaluate(() => {
    const key = 'askChatHistory:v1';
    const saved = JSON.parse(localStorage.getItem(key));
    saved.conversations[0].turns[0].payload = {status:'unsupported', answer:'Unsupported saved question.'};
    localStorage.setItem(key, JSON.stringify(saved));
  });
  await page.reload();
  await expect(page.locator('[data-agent-answer]')).toContainText('Unsupported saved question.');
  await expect(page.locator('[data-followup-section]')).toBeHidden();
  await page.locator('[data-saved-question-retry]').click();
  await expect(page.locator('[data-followup-section]')).toBeVisible();
  await expect(page.locator('[data-agent-submit]')).toBeEnabled();
});

test('Ask recovers when the active saved chat cannot be restored', async ({page}) => {
  const c = await prepare(page, 'baseline_points');
  await page.evaluate(() => {
    localStorage.removeItem('askChatHistory:v1');
    const key = Object.keys(localStorage).find(key => key.startsWith('askOpenTabs:v1:'));
    localStorage.setItem(key, JSON.stringify({open:['missing-chat'], active:'missing-chat', drafts:{}}));
  });
  await page.route('**/api/agent/history?conversation_id=missing-chat*', route => route.fulfill({status:503, body:'Unavailable'}));
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.reload();
  await expect(page.locator('[data-storage-notice]')).toContainText('could not be reached');
  await submit(page, c.turns[0].question);
  await expect(page.locator('[data-agent-tables]')).toContainText('11.7 per game');
  await expect(page.locator('.agent-turn-question').first()).toHaveText(c.turns[0].question);
  await expect(page.locator('[data-followup-section]')).toBeVisible();
  expect(errors).toEqual([]);
});

for (const width of [1280,768,390,320]) {
  test(`comparison whole section alignment at ${width}px`, async ({page},testInfo) => {
    await page.setViewportSize({width,height:1000});
    const c=await prepare(page,'two_player');
    await submit(page,c.turns[0].question);
    const section=page.locator('[data-agent-table-card]');
    const table=section.locator('.h2h-table');
    await expect(table.locator('.h2h-boxplot')).toHaveCount(10);
    await page.evaluate(()=>document.fonts.ready);
    const bounds=await section.boundingBox(), grid=await table.boundingBox();
    const center=await table.locator('thead th').nth(1).boundingBox();
    const detail=await section.locator('.comparison-details').boundingBox();
    const heading=await section.locator('[data-table-heading]').boundingBox();
    const scope=await section.locator('.metric-comparison').boundingBox();
    expect(Math.abs(grid.x-bounds.x)).toBeLessThan(1);
    expect(Math.abs(grid.width-bounds.width)).toBeLessThan(1);
    expect(Math.abs(center.x+center.width/2-(bounds.x+bounds.width/2))).toBeLessThan(1);
    expect(Math.abs(detail.x+detail.width-(grid.x+grid.width))).toBeLessThan(1);
    expect(Math.abs(heading.x-grid.x)).toBeLessThan(1);
    if(width<=600) expect(scope.y).toBeGreaterThanOrEqual(heading.y+heading.height);
    expect(await table.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.mouse.move(0,0);
    await page.keyboard.press("Escape");
    await section.screenshot({path:testInfo.outputPath(`whole-section-${width}.png`)});
    await table.locator('.h2h-plot-trigger').last().click();
    const tip=section.locator('.h2h-plot-tooltip').last();
    await expect(tip).toBeVisible();
    const tooltip=await tip.boundingBox();
    expect(tooltip.x).toBeGreaterThanOrEqual(0);
    expect(tooltip.x+tooltip.width).toBeLessThanOrEqual(width);
    await page.screenshot({path:testInfo.outputPath(`section-tooltip-${width}.png`)});
  });
}

test('renamed tabs persist, keep their original question, and can be found in history', async ({page}) => {
  const scenario = await prepare(page, 'baseline_points');
  const question = scenario.turns[0].question;
  await submit(page, question);
  const tab = page.getByRole('tab', {selected: true});
  await expect(tab).toHaveAttribute('title', question);
  const automatic = await tab.innerText();
  expect(automatic.length).toBeLessThanOrEqual(26);
  const rename = async name => {
    await page.locator('.chat-tab.is-active summary').click();
    await page.getByRole('button', {name: 'Rename', exact: true}).click();
    await page.getByRole('textbox', {name: 'Tab name', exact: true}).fill(name);
    await page.getByRole('button', {name: 'Save', exact: true}).click();
  };
  await rename('Scouting notes');
  await page.reload();
  await expect(tab).toHaveText('Scouting notes');
  await expect(tab).toHaveAttribute('title', question);
  await page.locator('[data-chat-more]').click();
  await page.locator('[data-history-search]').fill('scouting');
  const match = page.locator('[data-history-conversation-id]').filter({hasText: 'Scouting notes'});
  await match.click();
  await rename('');
  await expect(tab).toHaveText(automatic);
});

for (const width of [1280, 390]) {
  test(`interactive reports inspect games, rescope and compare at ${width}px`, async ({page}, testInfo) => {
    await page.setViewportSize({width, height:900});
    await prepare(page, 'baseline_points');
    await submit(page, 'How did Avery Example perform from 2025-04-01 through 2025-04-30 in the regular season?');
    const turn = page.locator('.agent-turn').last();
    const settings = turn.getByRole('form', {name:'Report settings'});
    await expect(settings).toBeVisible();
    await expect(turn.locator('.report-stats dd')).toHaveCount(4);
    await turn.locator('[data-chart-key="ast"]').click();
    await turn.locator('.agent-point').first().focus();
    await expect(turn.locator('[data-game-readout]')).toContainText('AST');
    await turn.locator('.report-log summary').click();
    await expect(turn.locator('.report-log tbody tr')).toHaveCount(6);
    await turn.locator('.report-log summary').click();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.screenshot({path:testInfo.outputPath('interactive.png'), fullPage:true});
    const update = async () => {
      const previous = await page.locator('.agent-turn').count();
      await settings.locator('[type=submit]').click();
      await expect(page.locator('.agent-turn')).toHaveCount(previous+1);
      await expect(page.locator('[data-agent-submit]')).toBeEnabled();
      await expect(settings).toBeVisible();
    };
    await settings.locator('[name=period]').selectOption('5');
    await settings.locator('[name=baseline]').selectOption('season');
    await update();
    await expect(turn.locator('.report-log tbody tr')).toHaveCount(5);
    await expect(turn.locator('.metric-comparison').first()).toContainText('Jul 1, 2024');
    await expect(turn.locator('.overview-chart')).toContainText('Baseline: 5.0');
    await turn.locator('[data-chart-key="ts_pct"]').click();
    await expect(turn.locator('.overview-chart')).toContainText('Baseline: 50.0%');
    const point = turn.locator('.overview-chart .agent-point').first();
    await expect(point).toHaveAttribute('aria-label', /TS%: [\d.]+%$/);
    await expect(point.locator('.agent-bar-value')).toHaveText(/[\d.]+%$/);
    await expect(point).toContainText(/TS%: [\d.]+%/);
    const values = turn.locator('.overview-chart .agent-point .agent-bar-value');
    expect(await values.evaluateAll(labels => labels.every(label => {
      const bounds = label.getBoundingClientRect();
      const chart = label.ownerSVGElement.getBoundingClientRect();
      return bounds.left >= chart.left && bounds.right <= chart.right;
    }))).toBe(true);
    await turn.getByText('Scoring breakdown', {exact:true}).click();
    await expect(turn.locator('.report-breakdown')).toContainText('PTS/36');
    await turn.screenshot({path:testInfo.outputPath('baseline.png')});
    await settings.getByRole('button',{name:'+ Compare player'}).click();
    await settings.locator('[name=peer]').fill('Blair Sample');
    await update();
    await expect(turn.locator('.compare-cards')).toContainText('Blair Sample');
    await turn.getByRole('button', {name:'Follow Avery Example'}).click();
    await expect(turn.getByRole('button', {name:'Unfollow Avery Example'})).toHaveAttribute('aria-pressed','true');
    await expect(turn.getByRole('button', {name:'Follow Blair Sample'})).toHaveAttribute('aria-pressed','false');
    await expect(turn.locator('.compare-scope')).toContainText('Apr 11, 2025');
    await settings.locator('[name=period]').selectOption('custom');
    await settings.locator('[name=start]').fill('2025-04-13');
    await update();
    await expect(turn.locator('.compare-scope')).toContainText('Apr 13, 2025');
    await expect(turn.locator('.h2h-table')).toBeVisible();
    await turn.screenshot({path:testInfo.outputPath('comparison.png')});
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.reload();
    await expect(page.locator('.agent-turn')).toHaveCount(4);
    await expect(turn.locator('.compare-scope')).toContainText('Apr 13, 2025');
  });
}

test('a pooled overview compares both players without turning into a phase split', async ({page}) => {
  await prepare(page, 'baseline_points');
  await submit(page, 'How did Avery Example perform in April 2025?');
  const turn = page.locator('.agent-turn').last();
  const controls = turn.locator('.report-controls');
  await controls.locator('[data-compare]').click();
  await controls.locator('[name=peer]').fill('Blair Sample');
  const stream = page.waitForResponse(r => r.url().includes('/api/agent/ask/stream'));
  await controls.locator('[type=submit]').click();
  const response = await stream;
  expect(response.status()).toBe(200);
  // The client may cancel its stream after the final event.
  await expect(page.locator('[data-agent-submit]')).toBeEnabled({timeout:15000});
  await expect(turn.locator('.compare-scope')).toContainText('Regular Season + Playoffs');
  await expect(turn.locator('.compare-cards')).toContainText('Blair Sample');
});

test('custom report dates update the previous season option in both directions', async ({page}) => {
  await prepare(page, 'baseline_points');
  await submit(page, 'How did Avery Example perform in April 2025?');
  const form = page.locator('.report-controls');
  const baseline = form.locator('[name=baseline]');
  const previous = baseline.locator('[value=prior-year]');
  await form.locator('[name=period]').selectOption('custom');
  await baseline.selectOption('prior-year');
  await form.locator('[name=start]').fill('2024-04-01');
  await form.locator('[name=end]').fill('2024-04-30');
  await expect(previous).toHaveJSProperty('disabled', true);
  await expect(previous).toHaveJSProperty('hidden', true);
  await expect(baseline).toHaveValue('auto');
  await form.locator('[name=end]').fill('2025-04-30');
  await form.locator('[name=start]').fill('2025-04-01');
  await expect(previous).toHaveJSProperty('disabled', false);
  await expect(previous).toHaveJSProperty('hidden', false);
  await baseline.selectOption('prior-year');
  await expect(baseline).toHaveValue('prior-year');
});

test('restored report shows its context once and falls back from an unavailable baseline', async ({page}) => {
  await prepare(page, 'baseline_points');
  await submit(page, 'How did Avery Example perform in April 2025?');
  await page.evaluate(() => {
    const key = 'askChatHistory:v1';
    const history = JSON.parse(localStorage.getItem(key));
    const payload = history.conversations[0].turns[0].payload;
    payload.publication_id = 'pub_0123456789abcdef';
    const evidence = payload.semantic_evidence;
    evidence.scope.report_baseline = 'prior-year';
    evidence.summary_paragraphs = ['Recorded scope.'];
    evidence.summary_context = 'Recorded scope.';
    localStorage.setItem(key, JSON.stringify(history));
  });
  await page.reload();
  await expect(page.locator('.overall-copy p')).toHaveText(['Recorded scope.']);
  const baseline = page.locator('.report-controls [name=baseline]');
  await expect(baseline).toHaveValue('auto');
  await expect(baseline.locator('[value=prior-year]')).toHaveCount(0);
});

test('account changes clear the open metric drawer and follow-up details', async ({page}) => {
  let user = {uid:'first', name:'First'};
  await page.route('**/api/account', route => route.fulfill({json:{enabled:true, user}}));
  await page.route('**/api/following', route => route.fulfill({json:{players:[]}}));
  await prepare(page, 'baseline_points');
  // Only the browser simulates account sessions. The fixture server runs as guest.
  await page.route('**/api/agent/ask**', route => route.fallback({
    headers: {...route.request().headers(), 'x-ask-account': '@guest'},
  }));
  await submit(page,'How did Avery Example perform in April 2025?');
  const open = page.getByRole('button',{name:/^PTS distribution:/}).first();
  const drawer = page.locator('.metric-drawer');
  await open.click();
  await expect(drawer).toContainText('Avery Example');
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true})));
  await expect(drawer).toBeHidden();
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true})));
  await open.click();
  await expect(drawer).toBeVisible();
  user = null;
  await page.evaluate(() => {
    const channel = new BroadcastChannel('nba-stats-desk-account');
    channel.postMessage('changed');
    channel.close();
  });
  await expect(page.locator('[data-ask-account]')).toHaveText('Sign in');
  await expect(drawer).toBeHidden();
  await expect(page.locator('.metric-drawer *')).toHaveCount(0);
  await expect(page.locator('[data-followup-context]')).toHaveText('');
  await expect(page.locator('[data-followup-suggestions] button')).toHaveCount(0);
});

test('restored reports retain independent trends and avoid changing an explicit comparison', async ({page}) => {
  await prepare(page, 'baseline_points');
  await submit(page, 'How did Avery Example perform from 2025-04-01 through 2025-04-30 in the regular season?');
  await page.evaluate(() => {
    const key = 'askChatHistory:v1';
    const history = JSON.parse(localStorage.getItem(key));
    const payload = history.conversations[0].turns[0].payload;
    payload.charts = [];
    payload.semantic_evidence.scope.comparison_intent.baseline_period = 'prior_season';
    localStorage.setItem(key, JSON.stringify(history));
  });
  await page.reload();
  await expect(page.locator('[data-chart-key="min"]')).toBeVisible();
  await expect(page.locator('.overview-chart .agent-point')).toHaveCount(6);
  await expect(page.locator('[data-chart-key="pts"]')).toHaveCount(0);
  await expect(page.locator('.report-controls')).toHaveCount(0);
});

test('typed baseline changes keep report dates and send the reference on recovery', async ({page}) => {
  await prepare(page, 'baseline_points');
  await submit(page, 'How did Avery Example perform from 2025-04-01 through 2025-04-15 in the regular season?');
  await submit(page, 'How did he perform using season baseline?');
  await expect(page.locator('.agent-turn').last().locator('[name=baseline]')).toHaveValue('season');
  await page.reload();
  const sent = page.waitForRequest('**/api/agent/ask/stream**');
  await submit(page, 'How did he perform using the same baseline?');
  expect((await sent).postDataJSON().previous_context.scope).toMatchObject({
    report_baseline:'season', start:'2025-04-01', end:'2025-04-15',
  });
  await expect(page.locator('.agent-turn').last().locator('[name=baseline]')).toHaveValue('season');
});
