/**
 * The shape of a state, drawn with strokes in the current text color. Each state has its own silhouette, so it can be
 * told apart without the hue: a circle with a tick is fine, a triangle with a bar needs a look, an octagon with a cross
 * is stopped, a plain ring is off and a solid disc is on. The text beside it always says the same thing; the glyph is
 * decoration for assistive technology.
 */
export type Shape = "ok" | "warn" | "stop" | "off" | "on";

const STROKE = { fill: "none", stroke: "currentColor", strokeWidth: 2.2, strokeLinecap: "round", strokeLinejoin: "round" } as const;

export function Glyph({ shape, className }: { shape: Shape; className?: string }) {
  return (
    <svg className={className ? `glyph ${className}` : "glyph"} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {shape === "ok" ? (
        <>
          <circle cx="12" cy="12" r="10" {...STROKE} />
          <path d="M7.4 12.4l3.2 3.2 6-6.6" {...STROKE} />
        </>
      ) : null}
      {shape === "warn" ? (
        <>
          <path d="M12 3L22 20.5H2L12 3Z" {...STROKE} />
          <path d="M12 9.6v4.6" {...STROKE} />
          <circle cx="12" cy="17.2" r="0.6" {...STROKE} />
        </>
      ) : null}
      {shape === "stop" ? (
        <>
          <path d="M8.2 2.4h7.6l5.8 5.8v7.6l-5.8 5.8H8.2l-5.8-5.8V8.2l5.8-5.8Z" {...STROKE} />
          <path d="M8.9 8.9l6.2 6.2M15.1 8.9l-6.2 6.2" {...STROKE} />
        </>
      ) : null}
      {shape === "off" ? <circle cx="12" cy="12" r="9" {...STROKE} /> : null}
      {shape === "on" ? <circle cx="12" cy="12" r="9" fill="currentColor" stroke="currentColor" strokeWidth={2.2} /> : null}
    </svg>
  );
}
