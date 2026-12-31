// 执行证据落盘：失败时保存截图 + Trace（zip），成功时仅保留摘要（不落每步截图，防文件膨胀）。
import { mkdir, access } from "node:fs/promises";

export async function ensureDir(dir) {
  try {
    await access(dir);
  } catch {
    await mkdir(dir, { recursive: true });
  }
  return dir;
}

/** 取证有独立的时间预算，避免沿用很短的定位超时。落盘成功才登记证据。 */
export async function saveScreenshot(page, artifactDir, filename) {
  if (!page || !artifactDir) return "";
  try {
    await ensureDir(artifactDir);
    const path = `${artifactDir}/${filename}`;
    await page.screenshot({ path, timeout: 3000 });
    return path;
  } catch {
    return "";
  }
}

/** 场景开始：开启 Trace（仅当配置了 artifactDir；失败时落盘，成功时丢弃）。 */
export async function startTrace(context, artifactDir) {
  if (!artifactDir) return null;
  await ensureDir(artifactDir);
  const tracePath = `${artifactDir}/trace.zip`;
  await context.tracing.start({ screenshots: true, snapshots: true });
  return tracePath;
}

/** 失败时：停止 Trace 落盘 + 保存当前页面截图（视口大小，避免整页截图含过长内容）。 */
export async function saveFailureArtifacts(context, page, artifactDir, tracePath) {
  const artifacts = {};
  if (!artifactDir) return artifacts;
  if (tracePath) {
    try {
      await context.tracing.stop({ path: tracePath });
      artifacts.tracePath = tracePath;
    } catch {
      /* Trace 保存失败不影响测试结果 */
    }
  }
  const screenshotPath = await saveScreenshot(page, artifactDir, "failure.png");
  if (screenshotPath) artifacts.screenshotPath = screenshotPath;
  return artifacts;
}

/** 成功/取消时：停止 Trace 但不落盘（只保留失败证据）。 */
export async function stopTraceWithoutSaving(context, tracePath) {
  if (!tracePath) return;
  try {
    await context.tracing.stop();
  } catch {
    /* ignore */
  }
}
