import { useState } from 'react';
import { setApiKey } from '../engine/extract';

export function ApiKeySettings({ hasKey, onChange }: { hasKey: boolean; onChange: (hasKey: boolean) => void }) {
  const [key, setKey] = useState('');
  return hasKey ? (
    <div style={{ fontSize: 11, marginBottom: 6, color: 'var(--c-text-secondary)' }}>
      AI 已配置 · 仅当前会话
      <button type="button" onClick={() => { setApiKey(''); setKey(''); onChange(false); }} style={{ marginLeft: 8, fontSize: 11 }}>清除 / 更换 Key</button>
    </div>
  ) : (
    <form onSubmit={(e) => { e.preventDefault(); if (!key.trim()) return; setApiKey(key); setKey(''); onChange(true); }}
      style={{ background: 'var(--c-warning-bg)', padding: '8px 10px', borderRadius: 6, marginBottom: 10, fontSize: 11 }}>
      <label htmlFor="llm-api-key">可选：配置 LongCat API Key 启用 AI</label>
      <input id="llm-api-key" type="password" name="llm-api-key" autoComplete="off" spellCheck={false} value={key}
        placeholder="输入个人 API Key…" onChange={e => setKey(e.target.value)}
        style={{ width: '100%', marginTop: 4, padding: '6px', border: '1px solid var(--c-border)', borderRadius: 4 }} />
      <button type="submit" disabled={!key.trim()} style={{ marginTop: 5 }}>启用 AI</button>
      <div style={{ marginTop: 5 }}>仅当前标签页会话保存，发送需求时调用 LongCat。不要使用共享生产密钥。没有 Key 可直接选样例、调参数、保存和导出。</div>
    </form>
  );
}