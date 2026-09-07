/** 受限/隐私模式下访问 Storage 本身也可能抛错，必须在 try 内取对象。 */
export function readStored(key: string): { value: string | null; error: string | null } {
  try { return { value: localStorage.getItem(key), error: null }; }
  catch { return { value: null, error: '浏览器不允许读取本地存储，请使用方案文件备份。' }; }
}

export function writeStored(key: string, value: string): string | null {
  try { localStorage.setItem(key, value); return null; }
  catch { return '自动保存失败（存储受限或空间不足），请立即下载方案备份。'; }
}