import assert from 'node:assert/strict';
import test from 'node:test';
import { exportStepBlob } from '../src/export/step';
import { generateFrame } from '../src/engine/generate';
import { presetSpec } from '../src/app/use-cases/presets';
import { loadKbNode } from './kb-node';

test('STEP Worker成功及失败均终止，重试使用独立实例', async () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'Worker');
  const workers: { terminated: boolean }[] = [];
  let fail = false;
  class FakeWorker {
    onmessage?: (event: { data: unknown }) => void;
    onerror?: (event: { message: string }) => void;
    terminated = false;
    constructor() { workers.push(this); }
    postMessage() {
      queueMicrotask(() => fail ? this.onerror?.({ message: 'wasm download failed' })
        : this.onmessage?.({ data: { ok: true, buf: new ArrayBuffer(32) } }));
    }
    terminate() { this.terminated = true; }
  }
  try {
    Object.defineProperty(globalThis, 'Worker', { configurable: true, value: FakeWorker });
    const kb = loadKbNode();
    const model = generateFrame(presetSpec('💻 电脑桌'), kb);
    assert.equal((await exportStepBlob(model, kb)).size, 32);
    fail = true;
    await assert.rejects(exportStepBlob(model, kb), /wasm download failed/);
    fail = false;
    assert.equal((await exportStepBlob(model, kb)).size, 32);
    assert.equal(workers.length, 3);
    assert.ok(workers.every(w => w.terminated));
  } finally {
    if (original) Object.defineProperty(globalThis, 'Worker', original);
    else Reflect.deleteProperty(globalThis, 'Worker');
  }
});