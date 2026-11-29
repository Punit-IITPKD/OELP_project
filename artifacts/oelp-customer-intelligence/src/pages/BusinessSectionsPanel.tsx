export type BusinessSectionsPanelProps = {
  sections: Array<{
    id: string;
    label: string;
    module: string;
    state: string | null;
    reasons: string[];
    limitation: string;
  }>;
  activeSectionId: string;
  onSelectSection(id: string): void;
  segmentation?: {
    population: number | null;
    assigned: number | null;
    unassigned: number | null;
    coverage: number | null;
    sizes: Array<{ segment: string; customers: number }>;
  } | null;
};

const shown = (value: string | number | null) => value === null ? 'Not reported' : String(value);

export default function BusinessSectionsPanel({
  sections,
  activeSectionId,
  onSelectSection,
  segmentation,
}: BusinessSectionsPanelProps) {
  const active = sections.find((section) => section.id === activeSectionId);

  return (
    <section className="oelp-sections" aria-label="Business intelligence sections">
      <style>{`
        .oelp-sections {
          --oelp-ink: #203b34; --oelp-muted: #718079; --oelp-line: #e3dfd3;
          --oelp-paper: #fcfbf6; --oelp-wash: #f4f1e8; --oelp-gold: #c99c58;
          color: var(--oelp-ink); display: grid; grid-template-columns: minmax(220px, 0.78fr) minmax(0, 1.7fr);
          gap: 18px; align-items: start; font-family: var(--app-font-sans, 'DM Sans', sans-serif);
        }
        .oelp-sections * { box-sizing: border-box; }
        .oelp-nav, .oelp-detail { min-width: 0; border: 1px solid var(--oelp-line); border-radius: 10px; background: var(--oelp-paper); }
        .oelp-nav { overflow: hidden; }
        .oelp-nav-head { padding: 18px 18px 14px; border-bottom: 1px solid var(--oelp-line); }
        .oelp-kicker { color: #a27848; font: 10px var(--app-font-mono, 'DM Mono', monospace); letter-spacing: .13em; text-transform: uppercase; }
        .oelp-nav-head h2, .oelp-detail h2 { margin: 6px 0 0; font: 600 19px/1.2 var(--app-font-serif, 'Newsreader', Georgia, serif); letter-spacing: -.025em; }
        .oelp-nav-head p { margin: 7px 0 0; color: var(--oelp-muted); font-size: 11px; line-height: 1.5; }
        .oelp-nav-list { display: grid; gap: 2px; padding: 8px; max-height: 670px; overflow: auto; }
        .oelp-nav-item { width: 100%; display: grid; grid-template-columns: 29px minmax(0, 1fr) 8px; align-items: center; gap: 9px; border: 1px solid transparent; border-radius: 6px; padding: 9px 8px; text-align: left; color: #52665d; background: transparent; font: 600 11px/1.35 var(--app-font-sans, 'DM Sans', sans-serif); cursor: pointer; }
        .oelp-nav-item:hover { background: #f4f2e9; color: var(--oelp-ink); }
        .oelp-nav-item[aria-pressed="true"] { border-color: #dcd5c3; background: #f2efe4; color: var(--oelp-ink); }
        .oelp-nav-item:focus-visible { outline: 3px solid #9a7b48; outline-offset: 2px; position: relative; z-index: 1; }
        .oelp-index { color: #a0a69e; font: 10px var(--app-font-mono, 'DM Mono', monospace); }
        .oelp-active-mark { width: 6px; height: 6px; border-radius: 50%; background: transparent; }
        .oelp-nav-item[aria-pressed="true"] .oelp-active-mark { background: var(--oelp-gold); }
        .oelp-detail { padding: clamp(18px, 3vw, 28px); }
        .oelp-detail-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; padding-bottom: 18px; border-bottom: 1px solid var(--oelp-line); }
        .oelp-module { margin-top: 8px; color: var(--oelp-muted); font: 10px var(--app-font-mono, 'DM Mono', monospace); overflow-wrap: anywhere; }
        .oelp-state { flex: 0 0 auto; max-width: 44%; padding: 6px 9px; border: 1px solid #dcd8cc; border-radius: 5px; color: #4f675b; background: #f5f3eb; font: 10px/1.3 var(--app-font-mono, 'DM Mono', monospace); overflow-wrap: anywhere; }
        .oelp-block { padding: 18px 0; border-bottom: 1px solid var(--oelp-line); }
        .oelp-block:last-child { border-bottom: 0; padding-bottom: 0; }
        .oelp-block h3 { margin: 0 0 10px; color: #52665d; font: 10px var(--app-font-mono, 'DM Mono', monospace); letter-spacing: .1em; text-transform: uppercase; }
        .oelp-reasons { display: grid; gap: 8px; margin: 0; padding-left: 18px; color: #52665d; font-size: 12px; line-height: 1.55; }
        .oelp-reasons li::marker { color: var(--oelp-gold); }
        .oelp-no-reasons, .oelp-no-segmentation { color: #879189; font-size: 11px; line-height: 1.55; }
        .oelp-gap { border: 1px solid #e7d5ae; border-left: 3px solid var(--oelp-gold); border-radius: 6px; padding: 12px 14px; color: #655337; background: #f7f2e6; font-size: 12px; line-height: 1.55; overflow-wrap: anywhere; }
        .oelp-gap strong { display: block; margin-bottom: 4px; font: 10px var(--app-font-mono, 'DM Mono', monospace); letter-spacing: .08em; text-transform: uppercase; }
        .oelp-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1px; margin: 0 0 14px; border: 1px solid var(--oelp-line); border-radius: 7px; overflow: hidden; background: var(--oelp-line); }
        .oelp-summary div { min-width: 0; padding: 10px; background: #faf9f4; }
        .oelp-summary dt { color: #879189; font: 9px var(--app-font-mono, 'DM Mono', monospace); text-transform: uppercase; letter-spacing: .05em; }
        .oelp-summary dd { margin: 6px 0 0; color: #315548; font: 500 14px var(--app-font-mono, 'DM Mono', monospace); overflow-wrap: anywhere; }
        .oelp-segment-list { display: grid; gap: 0; border-top: 1px solid #eeece4; }
        .oelp-segment-row { display: flex; justify-content: space-between; gap: 14px; padding: 10px 2px; border-bottom: 1px solid #eeece4; color: #52665d; font-size: 11px; }
        .oelp-segment-row strong { color: #315548; font: 500 11px var(--app-font-mono, 'DM Mono', monospace); }
        .oelp-empty { display: grid; min-height: 300px; place-items: center; text-align: center; padding: 28px; }
        .oelp-empty-inner { max-width: 360px; }
        .oelp-empty-rule { width: 34px; height: 2px; margin: 0 auto 15px; background: var(--oelp-gold); }
        .oelp-empty h2 { margin: 0; font: 600 21px var(--app-font-serif, 'Newsreader', Georgia, serif); }
        .oelp-empty p { margin: 9px 0 0; color: var(--oelp-muted); font-size: 12px; line-height: 1.6; }
        @media (max-width: 760px) { .oelp-sections { grid-template-columns: 1fr; gap: 12px; } .oelp-nav-list { display: flex; max-height: none; overflow-x: auto; padding: 9px; } .oelp-nav-item { flex: 0 0 190px; } .oelp-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
        @media (prefers-reduced-motion: no-preference) { .oelp-nav-item { transition: background-color .15s ease, color .15s ease; } }
      `}</style>
      <nav className="oelp-nav" aria-label="Analysis section navigation">
        <div className="oelp-nav-head">
          <div className="oelp-kicker">Phase 10 / review</div>
          <h2>Business sections</h2>
          <p>Evidence status is shown as supplied for this result.</p>
        </div>
        <div className="oelp-nav-list">
          {sections.map((section, index) => (
            <button
              className="oelp-nav-item"
              type="button"
              key={section.id}
              aria-pressed={section.id === activeSectionId}
              onClick={() => onSelectSection(section.id)}
            >
              <span className="oelp-index">{String(index + 1).padStart(2, '0')}</span>
              <span>{section.label}</span>
              <span className="oelp-active-mark" aria-hidden="true" />
            </button>
          ))}
        </div>
      </nav>

      <div className="oelp-detail" aria-live="polite">
        {!active ? (
          <div className="oelp-empty">
            <div className="oelp-empty-inner">
              <div className="oelp-empty-rule" />
              <div className="oelp-kicker">No section selected</div>
              <h2>Choose a result section</h2>
              <p>Select a section from the list to review its supplied status, reasons, and any implementation limitation.</p>
            </div>
          </div>
        ) : (
          <>
            <header className="oelp-detail-top">
              <div><div className="oelp-kicker">Section review</div><h2>{active.label}</h2><div className="oelp-module">Module: {active.module}</div></div>
              <span className="oelp-state" aria-label={`Status: ${active.state ?? 'No saved result selected'}`}>{active.state ?? 'No saved result selected'}</span>
            </header>
            <section className="oelp-block" aria-labelledby="oelp-reasons-heading">
              <h3 id="oelp-reasons-heading">Evidence reasons</h3>
              {active.reasons.length ? <ul className="oelp-reasons">{active.reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul> : <p className="oelp-no-reasons">No reasons supplied.</p>}
            </section>
            {active.limitation !== '' && (
              <aside className="oelp-block" aria-label="Implementation gap">
                <div className="oelp-gap"><strong>Implementation gap</strong>{active.limitation}</div>
              </aside>
            )}
            {segmentation && (
              <section className="oelp-block" aria-labelledby="oelp-segmentation-heading">
                <h3 id="oelp-segmentation-heading">Segmentation summary</h3>
                <dl className="oelp-summary">
                  <div><dt>Population</dt><dd>{shown(segmentation.population)}</dd></div>
                  <div><dt>Assigned</dt><dd>{shown(segmentation.assigned)}</dd></div>
                  <div><dt>Unassigned</dt><dd>{shown(segmentation.unassigned)}</dd></div>
                  <div><dt>Coverage</dt><dd>{shown(segmentation.coverage)}</dd></div>
                </dl>
                {segmentation.sizes.length ? (
                  <div className="oelp-segment-list" aria-label="Exact customer counts by segment">
                    {segmentation.sizes.map((item, index) => <div className="oelp-segment-row" key={`${index}-${item.segment}`}><span>{item.segment}</span><strong>{String(item.customers)}</strong></div>)}
                  </div>
                ) : <p className="oelp-no-segmentation">No segment sizes supplied.</p>}
              </section>
            )}
          </>
        )}
      </div>
    </section>
  );
}
