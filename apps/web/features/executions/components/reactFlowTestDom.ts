import { vi } from "vitest";

/** jsdom has no layout: React Flow needs a ResizeObserver and DOMMatrix to mount. Test-only. */
export function stubReactFlowDom(): void {
  class NoopResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", NoopResizeObserver);
  if (!("DOMMatrixReadOnly" in globalThis)) {
    class Matrix {
      m22 = 1;
    }
    vi.stubGlobal("DOMMatrixReadOnly", Matrix);
  }
}
