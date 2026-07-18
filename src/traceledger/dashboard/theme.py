"""Restrained FinOps visual system for the TraceLedger work app."""

APP_STYLES = """
<style>
  :root {
    --tl-ink: #17212b;
    --tl-muted: #66717d;
    --tl-faint: #8b96a3;
    --tl-canvas: #f6f7f8;
    --tl-surface: #ffffff;
    --tl-subtle: #eef2f3;
    --tl-line: #d7dde1;
    --tl-line-strong: #b9c3c9;
    --tl-accent: #0f766e;
    --tl-accent-hover: #115e59;
    --tl-focus: #0b6e99;
    --tl-warning: #8a5a00;
    --tl-danger: #b42318;
    --tl-success: #087a55;
  }

  [data-testid="stAppViewContainer"] {
    background: var(--tl-canvas);
    color: var(--tl-ink);
  }
  [data-testid="stHeader"] { background: color-mix(in srgb, var(--tl-canvas) 92%, transparent); }
  [data-testid="stMainBlockContainer"] {
    max-width: 1240px;
    padding-top: 3.5rem;
    padding-bottom: 4rem;
  }
  [data-testid="stSidebar"] {
    background: var(--tl-surface);
    border-right: 1px solid var(--tl-line);
  }
  [data-testid="stSidebarNav"] { display: none; }
  [data-testid="stSidebarContent"] { padding-top: 0.8rem; }
  [data-testid="stSidebar"] hr { margin: 0.85rem 0; }

  h1, h2, h3, h4 { color: var(--tl-ink); letter-spacing: -0.018em; }
  h1 { font-size: 1.65rem !important; line-height: 1.2 !important; }
  h2 { font-size: 1.22rem !important; }
  h3 { font-size: 1.02rem !important; }
  p, label, [data-testid="stCaptionContainer"] { color: var(--tl-muted); }

  [data-testid="stMetric"] {
    background: var(--tl-surface);
    border: 1px solid var(--tl-line);
    border-radius: 9px;
    min-height: 108px;
    padding: 0.8rem 0.9rem;
  }
  [data-testid="stMetricLabel"] p {
    color: var(--tl-muted);
    font-size: 0.78rem;
    font-weight: 650;
    letter-spacing: 0.02em;
  }
  [data-testid="stMetricValue"] {
    color: var(--tl-ink);
    font-size: 1.45rem;
    letter-spacing: -0.025em;
  }
  [data-testid="stMetricDelta"] { font-size: 0.76rem; }

  [data-testid="stVerticalBlockBorderWrapper"] {
    background: var(--tl-surface);
    border: 1px solid var(--tl-line) !important;
    border-radius: 9px;
    box-shadow: none;
  }
  [data-testid="stExpander"] {
    background: var(--tl-surface);
    border-color: var(--tl-line);
    border-radius: 8px;
    box-shadow: none;
  }
  [data-testid="stDataFrame"] {
    border: 1px solid var(--tl-line);
    border-radius: 8px;
    overflow: hidden;
  }
  [data-testid="stForm"] {
    background: var(--tl-surface);
    border-color: var(--tl-line) !important;
    border-radius: 9px;
  }

  div.stButton > button,
  div.stFormSubmitButton > button,
  div.stDownloadButton > button {
    min-height: 42px;
    border-color: var(--tl-line-strong);
    border-radius: 7px;
    box-shadow: none;
    font-weight: 650;
  }
  div.stButton > button[kind^="primary"],
  div.stFormSubmitButton > button[kind^="primary"] {
    background: var(--tl-accent);
    border-color: var(--tl-accent);
  }
  div.stButton > button[kind^="primary"] p,
  div.stFormSubmitButton > button[kind^="primary"] p { color: #ffffff; }
  div.stButton > button[kind^="primary"]:hover,
  div.stFormSubmitButton > button[kind^="primary"]:hover {
    background: var(--tl-accent-hover);
    border-color: var(--tl-accent-hover);
  }

  [data-testid="stTextInputRootElement"],
  [data-testid="stNumberInputContainer"],
  [data-baseweb="select"] > div {
    border-color: var(--tl-line-strong);
    border-radius: 7px;
  }
  button:focus-visible,
  input:focus-visible,
  textarea:focus-visible,
  [role="radio"]:focus-visible,
  [role="button"]:focus-visible,
  [data-testid="stExpander"] summary:focus-visible,
  a:focus-visible {
    outline: 3px solid var(--tl-focus) !important;
    outline-offset: 2px;
  }
  [data-baseweb="input"] > div:focus-within,
  [data-baseweb="textarea"] > div:focus-within,
  [data-baseweb="select"] > div:focus-within {
    border-color: var(--tl-focus) !important;
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--tl-focus) 20%, transparent) !important;
  }
  [data-testid="stCode"] {
    border: 1px solid var(--tl-line);
    border-radius: 7px;
  }
  code { overflow-wrap: anywhere; }
  hr { border-color: var(--tl-line) !important; }

  .tl-brand {
    color: var(--tl-ink);
    font-size: 1.05rem;
    font-weight: 760;
    letter-spacing: -0.02em;
    margin: 0.1rem 0 0.05rem;
  }
  .tl-brand-kicker {
    color: var(--tl-accent);
    font-size: 0.68rem;
    font-weight: 750;
    letter-spacing: 0.09em;
    text-transform: uppercase;
  }
  .tl-eyebrow {
    color: var(--tl-accent);
    font-size: 0.72rem;
    font-weight: 750;
    letter-spacing: 0.075em;
    margin-bottom: 0.2rem;
    text-transform: uppercase;
  }
  .tl-badge {
    background: var(--tl-subtle);
    border: 1px solid var(--tl-line);
    border-radius: 999px;
    color: var(--tl-muted);
    display: inline-block;
    font-size: 0.72rem;
    font-weight: 650;
    line-height: 1;
    padding: 0.35rem 0.55rem;
  }
  .tl-badge--success { color: var(--tl-success); }
  .tl-badge--warning { color: var(--tl-warning); }
  .tl-badge--danger { color: var(--tl-danger); }

  @media (max-width: 760px) {
    [data-testid="stMainBlockContainer"] { padding: 4rem 0.75rem 4rem; }
    [data-testid="stHorizontalBlock"] { gap: 0.55rem; flex-wrap: wrap; }
    [data-testid="stMetric"] { min-height: 96px; padding: 0.65rem 0.7rem; }
    h1 { font-size: 1.4rem !important; }
  }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      scroll-behavior: auto !important;
      transition-duration: 0.01ms !important;
    }
  }
</style>
"""

__all__ = ["APP_STYLES"]
