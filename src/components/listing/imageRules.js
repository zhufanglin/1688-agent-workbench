// 平台图片规则与本地图片工具（阶段5 从 ListingMaterialUpload.jsx 抽出的纯函数与常量）。

// 平台草稿页自己写的要求："比例1:1，尺寸800px及以上，小于5MB，格式为PNG/JPEG/JPG/BMP"。
// 前端按同一套规则先拦一道，否则用户会一路填到"保存草稿"才被平台的前端校验挡住。
export const ACCEPTED = ['image/png', 'image/jpeg', 'image/bmp'];
// 平台主图位就 5 个（发布页上有 5 个槽）。这不是建议值，是硬上限。
export const MAIN_SLOTS = 5;
export const PLATFORM_IMAGE_RULES = {
  formats: 'PNG / JPEG / BMP',
  mainMinSide: 800,
  mainRatioTolerance: 0.02,
  maxBytes: 5 * 1024 * 1024,
};

/** 读一张本地图片的宽高。node 环境没有 createImageBitmap，所以留了 Image 兜底。 */
export async function readImageSize(file) {
  if (typeof createImageBitmap === 'function') {
    try {
      const bitmap = await createImageBitmap(file);
      const size = { width: bitmap.width, height: bitmap.height };
      if (typeof bitmap.close === 'function') bitmap.close();
      return size;
    } catch {
      // 有些 JPEG（CMYK / 渐进式）和损坏文件会让 createImageBitmap 直接拒绝。
      // 这个异常以前会打断整个 addFiles —— **一张坏图能让整批照片都不出现**，
      // 而界面不给任何提示。退回 <img> 那条路；再读不到就返回 0×0，
      // 只是少一条尺寸提示，不会拦住提交。
    }
  }
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => { resolve({ width: image.naturalWidth, height: image.naturalHeight }); URL.revokeObjectURL(url); };
    image.onerror = () => { resolve({ width: 0, height: 0 }); URL.revokeObjectURL(url); };
    image.src = url;
  });
}

/** 按平台要求检查一张已选照片；asMain 时额外要求 1:1 与 ≥800px。 */
export function imageProblems(entry, { asMain } = {}) {
  const problems = [];
  const bytes = entry.bytes || 0;
  if (bytes > PLATFORM_IMAGE_RULES.maxBytes) {
    problems.push(`文件 ${(bytes / 1048576).toFixed(1)}MB 超过平台 5MB 上限`);
  }
  if (!entry.width || !entry.height) return problems;
  if (asMain) {
    if (Math.min(entry.width, entry.height) < PLATFORM_IMAGE_RULES.mainMinSide) {
      problems.push(`主图边长需 ≥${PLATFORM_IMAGE_RULES.mainMinSide}px（当前 ${entry.width}×${entry.height}）`);
    }
    if (Math.abs(entry.width / entry.height - 1) > PLATFORM_IMAGE_RULES.mainRatioTolerance) {
      problems.push(`主图必须 1:1（当前 ${entry.width}×${entry.height}）`);
    }
  }
  return problems;
}
