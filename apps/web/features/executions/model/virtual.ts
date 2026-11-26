/** Fixed-row-height windowing for the Timeline (ADR-032). */

export const VIRTUALISE_ABOVE = 200;
export const OVERSCAN = 20;

export interface Window {
  start: number; // first rendered row index
  end: number; // one past the last rendered row index
  virtual: boolean;
  padTop: number;
  padBottom: number;
}

export function windowRows(input: {
  total: number;
  scrollTop: number;
  viewport: number;
  rowHeight: number;
}): Window {
  const { total, scrollTop, viewport, rowHeight } = input;
  if (total <= VIRTUALISE_ABOVE) {
    return { start: 0, end: total, virtual: false, padTop: 0, padBottom: 0 };
  }
  const first = Math.max(0, Math.floor(scrollTop / rowHeight));
  const last = Math.min(total, Math.ceil((scrollTop + viewport) / rowHeight));
  const start = Math.max(0, first - OVERSCAN);
  const end = Math.min(total, last + OVERSCAN);
  return {
    start,
    end,
    virtual: true,
    padTop: start * rowHeight,
    padBottom: (total - end) * rowHeight,
  };
}
