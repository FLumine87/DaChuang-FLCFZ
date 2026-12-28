import { expect, test } from '@playwright/test';

test('首屏只有原始波浪，沿光带移动只显示对应的内容，移至留白处还原', async ({ page }) => {
  await page.goto('/?client=desktop#/');
  const wave = page.getByRole('group', { name: '三模态筛查示意' });
  const previews = wave.locator('.wave-drawing > g');
  const badges = wave.locator('.wave-pin span');
  await expect(wave).toBeVisible();
  await expect(previews).toHaveCount(0);
  await expect(badges).toHaveCount(0);
  await expect(wave.locator('.wave-detail')).toBeHidden();

  // 使用原图坐标，直接在波峰和光带中间移动，不依赖标记按钮。
  const box = (await wave.locator('.wave-drawing').boundingBox())!;
  const point = (x: number, y: number) =>
    page.mouse.move(box.x + x / 1254 * box.width, box.y + y / 1254 * box.height);
  for (const [x, y, layer] of [
    [395, 300, 'wave-voice'], [720, 550, 'wave-text'],
    [970, 490, 'wave-image'], [580, 480, 'wave-converge'],
  ] as const) {
    await point(x, y);
    await expect(previews).toHaveCount(1);
    await expect(previews).toHaveClass(layer);
    await expect(badges).toHaveCount(1);
  }
  await point(740, 340);
  await expect(previews).toHaveCount(0);
  await expect(badges).toHaveCount(0);
  await expect(wave.locator('.wave-detail')).toBeHidden();
  // 光标留在波峰上刷新，等待下一次主动移动才显示。
  await point(395, 300);
  await expect(previews).toHaveClass('wave-voice');
  await page.reload();
  await expect(wave).toBeVisible();
  await expect(previews).toHaveCount(0);
});

test('首页光带支持悬停和键盘，收起说明后仍能使用体验入口', async ({ page }) => {
  await page.goto('/?client=desktop#/');
  const wave = page.getByRole('group', { name: '三模态筛查示意' });
  const detail = wave.locator('.wave-detail');
  await expect(wave).toBeVisible();
  await expect(detail).toBeHidden();
  for (const name of ['语音分析', '文本分析', '图像分析', '跨模态融合']) {
    const marker = wave.getByRole('button', { name });
    await marker.hover();
    await expect(marker).toHaveAttribute('aria-expanded', 'true');
    await expect(detail).toContainText(name);
  }
  await page.mouse.move(0, 0);
  await expect(detail).toBeHidden();
  const start = page.getByRole('button', { name: '立即体验' });
  await start.focus();
  await page.keyboard.press('Tab');
  await expect(detail).toContainText('语音分析');
  await page.keyboard.press('Escape');
  await expect(detail).toBeHidden();
  await page.keyboard.press('Enter');
  await expect(detail).toContainText('语音分析');
  await start.click();
  await expect(page).toHaveURL(/#\/login$/);
});

test.describe('手机光带', () => {
  test.use({ hasTouch: true, viewport: { width: 375, height: 667 }, reducedMotion: 'reduce', colorScheme: 'light' });

  test('可切换主题和点按说明，减弱动效后保留交互和两个入口', async ({ page }) => {
    await page.goto('/?client=mobile#/');
    const wave = page.getByRole('group', { name: '三模态筛查示意' });
    const detail = wave.locator('.wave-detail');
    const fusion = wave.getByRole('button', { name: '跨模态融合' });
    await expect(wave).toBeInViewport({ ratio: 1 });
    await page.getByRole('button', { name: '切换到深色模式' }).tap();
    await expect(page.locator('html')).toHaveClass(/dark/);
    await fusion.tap();
    await expect(detail).toContainText('相似案例');
    await expect(wave.locator('.wave-converge path').first()).toHaveCSS('animation-name', 'none');
    await fusion.tap();
    await expect(detail).toBeHidden();
    await wave.getByRole('button', { name: '图像分析' }).tap();
    await expect(detail).toContainText('面部表情');
    await expect(wave.locator('.wave-image image')).toBeVisible();
    await page.getByRole('heading').tap();
    await expect(detail).toBeHidden();
    await expect(wave.locator('.wave-image')).toHaveCount(0);
    await expect(page.getByRole('button', { name: '立即体验' })).toBeInViewport({ ratio: 1 });
    const intro = page.getByRole('button', { name: '了解平台' });
    await expect(intro).toBeInViewport({ ratio: 1 });
    await intro.tap();
    await expect(page).toHaveURL(/#\/intro$/);
  });
});
