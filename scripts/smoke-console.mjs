import assert from 'node:assert/strict';
import { join } from 'node:path';

// Run test:dispatch first to publish the synthetic Side door graph.
const { chromium } = await import(process.env.DOORSTEP_PLAYWRIGHT ?? 'playwright-core');
const base = process.env.DOORSTEP_SMOKE_ORIGIN ?? 'http://127.0.0.1:18080';
const browser = await chromium.launch({ channel: process.env.DOORSTEP_BROWSER ?? 'msedge' });
const signIn = async (page, username, password = 'changeme') => {
  await page.goto(base + '/console');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
};

try {
  for (const width of [1366, 390, 320]) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: 'reduce' });
    await page.goto(base + '/');
    await page.getByRole('heading', { level: 1 }).waitFor();
    if (width < 600) await page.getByRole('button', { name: 'Menu', exact: true }).click();
    await page.getByRole('link', { name: 'Staff console', exact: true }).filter({ visible: true }).click();
    await page.getByRole('heading', { name: 'Staff console' }).waitFor();
    assert.equal(await page.locator('.console-header__inner').evaluate(node => getComputedStyle(node).display), 'flex');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.goto(base + '/try/?code=DS-9QX2-7');
    await page.getByRole('heading', { name: 'Try finding a door.' }).waitFor();
    assert.equal(await page.locator('input').first().inputValue(), 'DS-9QX2-7');
    await page.getByRole('button', { name: /couldn't find it/i }).click();
    await page.getByRole('button', { name: 'Mapper verified' }).click();
    await page.getByRole('button', { name: /couldn't find it/i }).click();
    await page.getByRole('button', { name: 'Mapper verified' }).waitFor();
    await page.getByRole('tab', { name: 'From caller location' }).click();
    const marker = page.getByRole('button', { name: /Place caller marker/ });
    await marker.press('ArrowRight');
    await marker.press('Enter');
    await page.getByText('3 nearby doors').waitFor();
    await page.goto(base + '/responder/invalid');
    await page.getByRole('heading', { name: 'Invalid Doorstep link' }).waitFor();
    await page.close();
    console.log(`Production styles, navigation, demo and keyboard placement at ${width}px`);
  }

  const page = await browser.newPage({ viewport: { width: 1366, height: 850 } });
  await page.goto(base + '/');
  const nav = page.getByRole('navigation', { name: 'Main' });
  await nav.getByRole('link', { name: 'How it works' }).click();
  await nav.getByRole('link', { name: 'The pilot' }).click();
  await page.waitForURL(base + '/pilot');
  await nav.getByRole('link', { name: 'The pilot' }).click();
  await page.goBack();
  await page.waitForURL(base + '/');
  for (const route of ['/how', '/privacy', '/pilot']) {
    await page.goto(base + route);
    await page.getByRole('heading', { level: 1 }).waitFor();
  }
  await page.goto(base + '/report');
  await page.getByLabel('Building code and optional unit').fill('RV-2GK9-9');
  await page.getByLabel('Details').fill('Synthetic browser verification');
  await page.getByRole('button', { name: 'Send report' }).click();
  await page.getByText('Report received.').waitFor();
  await signIn(page, 'mapper-1');
  await page.getByText('Mapper accounts sign in through the Doorstep Android app.').waitFor();
  await signIn(page, 'reviewer-1');
  await page.getByRole('button', { name: 'Possible duplicates' }).click();
  await page.getByRole('button', { name: /^Compare/ }).first().click();
  await page.getByRole('heading', { name: 'Compare captures' }).waitFor();
  const comparisons = await page.getByRole('button', { name: /^Merge into/ }).allTextContents();
  assert.equal(comparisons.length, 2);
  assert.notEqual(comparisons[0], comparisons[1]);
  for (const [tab, heading] of [
    ['Walking graph', 'Walking graph'], ['Field feedback', 'Field feedback'], ['Registry', 'Registry'],
  ]) {
    await page.getByRole('button', { name: tab, exact: true }).click();
    await page.getByRole('heading', { name: heading, exact: true }).waitFor();
  }
  await page.getByLabel('Landmark or colour').fill('Main');
  await page.getByRole('button', { name: 'Find structures' }).click();
  await page.getByRole('button', { name: 'Main block', exact: true }).click();
  await page.getByRole('button', { name: 'Show code card for unit 2' }).click();
  await page.getByRole('heading', { name: 'RV-2GK9-9 · Unit 2' }).waitFor();
  await page.getByRole('button', { name: 'Field feedback', exact: true }).click();
  await page.getByRole('button', { name: 'Reports', exact: true }).click();
  await page.getByText('Synthetic browser verification', { exact: true }).first().waitFor();
  await page.getByRole('button', { name: 'Walking graph', exact: true }).click();
  await page.getByRole('button', { name: 'Copy to draft' }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Administration', exact: true }).count(), 0);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await page.getByRole('button', { name: 'Sign in', exact: true }).waitFor();
  await signIn(page, 'admin', process.env.DOORSTEP_SMOKE_ADMIN_PASSWORD ?? 'changeme_admin_password');
  await page.getByRole('button', { name: 'Administration', exact: true }).click();
  await page.getByRole('heading', { name: 'Administration', exact: true }).waitFor();
  await page.getByText('Devices', { exact: true }).click();
  await page.getByText('Recent audit', { exact: true }).click();
  assert.equal(new URL(await page.getByRole('link', { name: base, exact: true }).getAttribute('href')).origin, base);
  if (process.env.DOORSTEP_SCREENSHOTS) {
    await page.screenshot({ path: join(process.env.DOORSTEP_SCREENSHOTS, 'staff-administration.png') });
  }
  await signIn(page, 'dispatcher-1');
  await page.getByRole('button', { name: 'New call' }).click();
  await page.getByRole('button', { name: 'Share caller location' }).click();
  const callerUrl = await page.getByRole('link', { name: 'Open caller link' }).getAttribute('href');
  const caller = await browser.newPage({ viewport: { width: 390, height: 850 } });
  await caller.goto(callerUrl);
  await caller.getByLabel('Nearby landmark').fill('Main block');
  await caller.getByRole('button', { name: 'Send landmark' }).click();
  await caller.getByText('Location sent.').waitFor();
  await page.getByText('Caller landmark · Main block').waitFor();
  await page.getByLabel('Building code and optional unit').fill('RV-2GK9-9 / 2');
  await page.getByRole('button', { name: 'Locate by code' }).click();
  await page.getByRole('button', { name: 'Compute walking route' }).click();
  await page.getByText('Choose a different access point and compute the route again.').waitFor();
  await page.getByLabel('Start at').selectOption({ label: 'Main gate' });
  await page.getByRole('button', { name: 'Compute walking route' }).click();
  await page.getByText('Current route · Main gate').waitFor();
  if (process.env.DOORSTEP_SCREENSHOTS) {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: join(process.env.DOORSTEP_SCREENSHOTS, 'staff-dispatch.png') });
  }
  await page.getByLabel('Responder call sign').fill('Browser test');
  await page.getByRole('button', { name: 'Assign responder', exact: true }).click();
  const url = await page.getByRole('link', { name: 'Open latest responder link' }).getAttribute('href');
  assert.equal(new URL(url).origin, base);
  const phone = await browser.newPage({ viewport: { width: 390, height: 850 }, hasTouch: true });
  await phone.goto(url);
  await phone.getByText('Side door', { exact: true }).waitFor();
  assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  if (process.env.DOORSTEP_SCREENSHOTS) {
    await phone.screenshot({ path: join(process.env.DOORSTEP_SCREENSHOTS, 'phone-responder.png') });
  }
  await phone.context().setOffline(true);
  await phone.getByRole('button', { name: 'Reached', exact: true }).click();
  await phone.getByRole('button', { name: 'Retry saved outcome' }).waitFor();
  await phone.context().setOffline(false);
  await phone.getByRole('button', { name: 'Retry saved outcome' }).click();
  await phone.getByText('Outcome received.').waitFor();
  await page.getByRole('button', { name: 'Close incident' }).click();
  await page.getByText(/closed ·/).first().waitFor();
  await phone.reload();
  await phone.getByText(/dispatch has ended/i).waitFor();
  console.log('Staff roles, gate selection, mobile responder, offline retry and closure');
} finally {
  await browser.close();
}
