declare module 'plotly.js-dist-min' {
  export function react(
    root: HTMLElement,
    data: Record<string, unknown>[],
    layout?: Record<string, unknown>,
    config?: Record<string, unknown>
  ): Promise<HTMLElement>;

  export function purge(root: HTMLElement): void;

  export interface PlotlyStatic {
    react: typeof react;
    purge: typeof purge;
  }

  const Plotly: PlotlyStatic;
  export default Plotly;
}
