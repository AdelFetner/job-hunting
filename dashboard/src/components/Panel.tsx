import type { ReactNode } from "react";
import { Glyph, type Shape } from "./Glyph";

/**
 * A framed zone of the screen: a title row (the heading, then whatever belongs beside it) and a body. A body that has
 * more than fits scrolls inside the panel, never the page; a panel that is `empty` (one sentence where its data will
 * be) is as tall as that sentence, not as tall as its column.
 */
export function Panel({
  id,
  title,
  aside,
  empty = false,
  className,
  children,
}: {
  id: string;
  title: ReactNode;
  aside?: ReactNode;
  empty?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  const classes = ["panel", empty ? "panel-empty" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <section className={classes} aria-labelledby={id}>
      <header className="panel-head">
        <h2 id={id}>{title}</h2>
        {aside}
      </header>
      <div className="panel-body">{children}</div>
    </section>
  );
}

/**
 * A zone with nothing to show costs one line: its title, a shape that says how that is (a tick when nothing is wrong,
 * a triangle when it could not be told) and one sentence. No frame, no body.
 */
export function Line({ id, title, shape, className, children }: { id: string; title: string; shape?: Shape; className?: string; children: ReactNode }) {
  return (
    <section className={className ? `line ${className}` : "line"} aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {shape ? <Glyph shape={shape} className="line-glyph" /> : null}
      <p className="note">{children}</p>
    </section>
  );
}

/** A value that is not there: a short grey mark, never a number and never a word the reader has to decode. */
export function Dash() {
  return <span className="dash" role="img" aria-label="No data" />;
}
