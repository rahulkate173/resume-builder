"""
backend/app/services/latex_templates.py
Four production-quality LaTeX resume templates:
1. Executive Monochrome (Jake's Resume / ATS gold standard)
2. Modern Tech Minimal (monospace metadata tags)
3. Classic Serif Academic (Harvard/Ivy-style)
4. Compact Two-Column (high-density)
"""

from __future__ import annotations

from typing import Any

from app.services.template_loader import (
    find_template_meta,
    is_self_contained_latex,
    load_templates_index,
)


# ══════════════════════════════════════════════════════════════════════════════
# Template 1: Executive Monochrome (ATS Gold Standard)
# ══════════════════════════════════════════════════════════════════════════════

EXECUTIVE_MONOCHROME = r"""
\documentclass[letterpaper,10pt]{article}

\usepackage[empty]{fullpage}
\usepackage{titlesec}
\usepackage[usenames,dvipsnames]{color}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{fancyhdr}
\usepackage[english]{babel}
\usepackage{tabularx}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\setlist[itemize]{topsep=1pt,itemsep=0pt,parsep=0pt,partopsep=0pt}
\input{glyphtounicode}

\pagestyle{fancy}
\fancyhf{}
\fancyfoot{}
\renewcommand{\headrulewidth}{0pt}
\renewcommand{\footrulewidth}{0pt}
\addtolength{\oddsidemargin}{-0.55in}
\addtolength{\evensidemargin}{-0.55in}
\addtolength{\textwidth}{1.1in}
\addtolength{\topmargin}{-.55in}
\addtolength{\textheight}{1.15in}
\urlstyle{same}
\raggedbottom
\raggedright
\setlength{\tabcolsep}{0in}

\titleformat{\section}{\vspace{-2pt}\bfseries\raggedright\large}{}{0em}{}[\color{black}\titlerule\vspace{2pt}]
\pdfgentounicode=1

\newcommand{\resumeItem}[1]{\item\small{#1}}
\newcommand{\resumeSubheading}[4]{
  \item
    \begin{tabular*}{0.97\textwidth}[t]{@{}p{0.73\textwidth}@{\extracolsep{\fill}}r@{}}
      \textbf{#1} & #2 \\
      \textit{\small #3} & \textit{\small #4} \\
    \end{tabular*}\vspace{1pt}
}
\newcommand{\resumeProjectHeading}[2]{
    \item
    \begin{tabular*}{0.97\textwidth}[t]{@{}p{0.78\textwidth}@{\extracolsep{\fill}}r@{}}
      \small #1 & #2 \\
    \end{tabular*}\vspace{1pt}
}
\newcommand{\resumeSubItem}[1]{\resumeItem{#1}}
\renewcommand\labelitemii{$\vcenter{\hbox{\tiny$\bullet$}}$}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}, topsep=1pt, itemsep=2pt, parsep=0pt, partopsep=0pt]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}\vspace{1pt}}
\newcommand{\resumeItemListStart}{\begin{itemize}[leftmargin=0.18in, topsep=1pt, itemsep=0pt, parsep=0pt, partopsep=0pt]}
\newcommand{\resumeItemListEnd}{\end{itemize}\vspace{1pt}}

\begin{document}

\begin{center}
    \textbf{\Huge \scshape {{NAME}}} \\ \vspace{1pt}
    \small {{PHONE}} $|$
    \href{mailto:{{EMAIL}}}{\underline{{{EMAIL}}}} $|$
    \href{{{LINKEDIN}}}{\underline{LinkedIn}} $|$
    \href{{{GITHUB}}}{\underline{GitHub}}
    {{EXTRA_LINKS}}
\end{center}

{{PROFESSIONAL_SUMMARY_SECTION}}

\section{Education}
  \resumeSubHeadingListStart
    {{EDUCATION_ENTRIES}}
  \resumeSubHeadingListEnd

\section{Experience}
  \resumeSubHeadingListStart
    {{EXPERIENCE_ENTRIES}}
  \resumeSubHeadingListEnd

\section{Projects}
    \resumeSubHeadingListStart
      {{PROJECT_ENTRIES}}
    \resumeSubHeadingListEnd

\section{Technical Skills}
 \begin{itemize}[leftmargin=0.15in, label={}, topsep=2pt, itemsep=1pt, parsep=0pt, partopsep=0pt]
    \small{\item{
     \textbf{Skills}{: {{SKILLS}}} \\
     \textbf{Languages}{: {{LANGUAGES}}}
    }}
 \end{itemize}

 {{CERTIFICATIONS_SECTION}}
{{ACHIEVEMENTS_SECTION}}
{{COMPETITIVE_SECTION}}

\end{document}
"""


# ══════════════════════════════════════════════════════════════════════════════
# Template 2: Modern Tech Minimal
# ══════════════════════════════════════════════════════════════════════════════

MODERN_TECH_MINIMAL = r"""
\documentclass[10pt,letterpaper]{article}

\usepackage[top=0.45in, bottom=0.45in, left=0.5in, right=0.5in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{xcolor}
\usepackage{titlesec}
\usepackage{array}
\definecolor{accent}{HTML}{111111}
\definecolor{muted}{HTML}{555555}

\setlength{\parindent}{0pt}
\titleformat{\section}{\normalsize\bfseries\color{accent}}{}{0em}{}[\vspace{1pt}\rule{\linewidth}{0.5pt}\vspace{1pt}]
\titlespacing*{\section}{0pt}{5pt}{2pt}
\setlist[itemize]{leftmargin=*, topsep=1pt, itemsep=0pt, parsep=0pt, partopsep=0pt}
\newcommand{\resumeSubheading}[4]{\noindent\textbf{#3}\hfill #2\\\textit{#1}\hfill\textit{#4}\par\vspace{1pt}}
\newcommand{\resumeProjectHeading}[2]{\noindent #1\hfill #2\par\vspace{1pt}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItem}[1]{\item #1}
\newcommand{\resumeItemListEnd}{\end{itemize}}

\begin{document}
\pagestyle{empty}

{\Huge\bfseries {{NAME}}} \hfill
\small\texttt{\href{mailto:{{EMAIL}}}{{{EMAIL}}}} $\cdot$
\texttt{{{PHONE}}} $\cdot$
\href{{{LINKEDIN}}}{\texttt{LinkedIn}} $\cdot$
\href{{{GITHUB}}}{\texttt{GitHub}}
{{EXTRA_LINKS}}

\vspace{2pt}
\hrule
\vspace{3pt}

{{PROFESSIONAL_SUMMARY_SECTION}}

\section{Experience}
{{EXPERIENCE_ENTRIES}}

\section{Projects}
{{PROJECT_ENTRIES}}

\section{Education}
{{EDUCATION_ENTRIES}}

\section{Skills \& Technologies}
\textbf{Technical:} {{SKILLS}} \\
\textbf{Languages:} {{LANGUAGES}}

{{CERTIFICATIONS_SECTION}}
{{ACHIEVEMENTS_SECTION}}

\end{document}
"""


# ══════════════════════════════════════════════════════════════════════════════
# Template 3: Classic Serif Academic (Harvard/Ivy style)
# ══════════════════════════════════════════════════════════════════════════════

CLASSIC_SERIF_ACADEMIC = r"""
\documentclass[10pt,letterpaper]{article}

\usepackage[top=0.45in, bottom=0.45in, left=0.5in, right=0.5in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{mathptmx}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{titlesec}

\titleformat{\section}{\normalsize\bfseries\scshape}{}{0em}{}[\rule{\linewidth}{0.4pt}]
\titlespacing*{\section}{0pt}{5pt}{2pt}
\setlength{\parindent}{0pt}
\setlist[itemize]{leftmargin=1.4em, topsep=1pt, itemsep=0pt, parsep=0pt, partopsep=0pt}
\newcommand{\resumeSubheading}[4]{\noindent\textbf{#3}\hfill #2\\\textit{#1}\hfill\textit{#4}\par\vspace{1pt}}
\newcommand{\resumeProjectHeading}[2]{\noindent #1\hfill #2\par\vspace{1pt}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItem}[1]{\item #1}
\newcommand{\resumeItemListEnd}{\end{itemize}}

\begin{document}
\pagestyle{empty}

\begin{center}
{\LARGE\scshape\bfseries {{NAME}}}\\[2pt]
\small {{PHONE}} $\cdot$ \href{mailto:{{EMAIL}}}{{{EMAIL}}} $\cdot$
\href{{{LINKEDIN}}}{LinkedIn} $\cdot$
\href{{{GITHUB}}}{GitHub}{{EXTRA_LINKS}}\\
\end{center}
\vspace{2pt}

{{PROFESSIONAL_SUMMARY_SECTION}}

\section{Education}
{{EDUCATION_ENTRIES}}

\section{Professional Experience}
{{EXPERIENCE_ENTRIES}}

\section{Research \& Projects}
{{PROJECT_ENTRIES}}

\section{Skills}
\textbf{Technical Skills:} {{SKILLS}} \\
\textbf{Programming Languages:} {{LANGUAGES}}

{{CERTIFICATIONS_SECTION}}
{{ACHIEVEMENTS_SECTION}}

\end{document}
"""


# ══════════════════════════════════════════════════════════════════════════════
# Template 4: Compact Two-Column (high-density for senior engineers)
# ══════════════════════════════════════════════════════════════════════════════

COMPACT_TWO_COLUMN = r"""
\documentclass[10pt,letterpaper]{article}

\usepackage[top=0.45in, bottom=0.45in, left=0.5in, right=0.5in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{multicol}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\usepackage{titlesec}
\usepackage{xcolor}
\definecolor{sidebar}{HTML}{F5F5F5}

\titleformat{\section}{\normalsize\bfseries\uppercase}{}{0em}{}[\vspace{1pt}\rule{\linewidth}{0.3pt}]
\titlespacing*{\section}{0pt}{4pt}{2pt}
\setlist[itemize]{leftmargin=*, topsep=1pt, itemsep=0pt, parsep=0pt, partopsep=0pt}
\newcommand{\resumeSubheading}[4]{\noindent\textbf{#3}\hfill #2\\\textit{#1}\hfill\textit{#4}\par}
\newcommand{\resumeProjectHeading}[2]{\noindent #1\hfill #2\par}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItem}[1]{\item #1}
\newcommand{\resumeItemListEnd}{\end{itemize}}

\begin{document}
\pagestyle{empty}

% Header
\begin{center}
{\huge\bfseries {{NAME}}} \\[2pt]
\small \href{mailto:{{EMAIL}}}{{{EMAIL}}} \quad
{{PHONE}} \quad
\href{{{LINKEDIN}}}{linkedin} \quad
\href{{{GITHUB}}}{github}{{EXTRA_LINKS}}
\end{center}
\vspace{2pt}\hrule\vspace{4pt}

{{PROFESSIONAL_SUMMARY_SECTION}}

\begin{multicols}{2}

\section{Experience}
{{EXPERIENCE_ENTRIES}}

\columnbreak

\section{Skills}
\textbf{Technical:} {{SKILLS}} \\[2pt]
\textbf{Languages:} {{LANGUAGES}}

\section{Education}
{{EDUCATION_ENTRIES}}

\section{Projects}
{{PROJECT_ENTRIES}}

{{CERTIFICATIONS_SECTION}}
{{ACHIEVEMENTS_SECTION}}

\end{multicols}

\end{document}
"""


# ── Registry ──────────────────────────────────────────────────────────────────

TEMPLATES: dict[str, dict] = {
    "executive": {
        "name": "Executive Monochrome",
        "description": "ATS gold standard — single column, Jake's Resume inspired. Best for corporate & engineering roles.",
        "template": EXECUTIVE_MONOCHROME,
    },
    "modern": {
        "name": "Modern Tech Minimal",
        "description": "Clean layout with monospace metadata. Ideal for tech & startup roles.",
        "template": MODERN_TECH_MINIMAL,
    },
    "classic": {
        "name": "Classic Serif Academic",
        "description": "Traditional Harvard/Ivy-style layout. Perfect for research, academia, and finance.",
        "template": CLASSIC_SERIF_ACADEMIC,
    },
    "compact": {
        "name": "Compact Two-Column",
        "description": "High-density layout for senior engineers with extensive experience.",
        "template": COMPACT_TWO_COLUMN,
    },
}


CORE_TEMPLATE_META: dict[str, dict[str, Any]] = {
    "executive": {
        "key": "executive",
        "label": "Executive",
        "tag": "ATS",
        "name": "Executive Monochrome",
        "description": "ATS gold standard — single column, Jake's Resume inspired. Best for corporate & engineering roles.",
        "source": "built_in",
        "page": 0,
        "author": "BuildCV",
        "license": "MIT",
        "documentclass": "article",
        "top_pick": True,
        "tags": ["ATS", "Single-Column", "Engineering"],
    },
    "modern": {
        "key": "modern",
        "label": "Modern",
        "tag": "Tech",
        "name": "Modern Tech Minimal",
        "description": "Clean layout with monospace metadata. Ideal for tech & startup roles.",
        "source": "built_in",
        "page": 0,
        "author": "BuildCV",
        "license": "MIT",
        "documentclass": "article",
        "top_pick": True,
        "tags": ["Minimal", "Tech", "Startup"],
    },
    "classic": {
        "key": "classic",
        "label": "Classic",
        "tag": "Academic",
        "name": "Classic Serif Academic",
        "description": "Traditional Harvard/Ivy-style layout. Perfect for research, academia, and finance.",
        "source": "built_in",
        "page": 0,
        "author": "BuildCV",
        "license": "MIT",
        "documentclass": "article",
        "top_pick": True,
        "tags": ["Academic", "Serif", "Research"],
    },
    "compact": {
        "key": "compact",
        "label": "Compact",
        "tag": "Senior",
        "name": "Compact Two-Column",
        "description": "High-density layout for senior engineers with extensive experience.",
        "source": "built_in",
        "page": 0,
        "author": "BuildCV",
        "license": "MIT",
        "documentclass": "article",
        "top_pick": False,
        "tags": ["Two-Column", "Senior", "High-Density"],
    },
}

def get_template_names() -> list[str]:
    """Return core built-in template keys (with {{PLACEHOLDER}} tokens)."""
    return list(TEMPLATES.keys())


def get_all_template_names() -> list[str]:
    """Return all valid template keys from lightweight templates_index.json."""
    keys = list(TEMPLATES.keys())
    seen = set(keys)
    for item in load_templates_index():
        k = str(item.get("id") or item.get("key") or "").strip().lower()
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def is_overleaf_template(key: str) -> bool:
    meta = find_template_meta(key)
    return bool(meta and str(meta.get("source") or "").lower() == "overleaf")


def is_valid_template(key: str) -> bool:
    cleaned = (key or "").strip().lower()
    if cleaned in TEMPLATES:
        return True
    return find_template_meta(cleaned) is not None


def get_compatible_core_template_key(key: str) -> str:
    """Pick the closest built-in placeholder template using lightweight metadata only."""
    cleaned = (key or "").strip().lower()
    if cleaned in TEMPLATES:
        return cleaned
    entry = find_template_meta(cleaned)
    if not entry:
        return "executive"
    haystack = " ".join([
        str(entry.get("name") or entry.get("label") or ""),
        str(entry.get("description") or ""),
        str(entry.get("category") or ""),
        str(entry.get("documentclass") or ""),
        " ".join(str(t) for t in (entry.get("tags") or [])),
    ]).lower()
    if any(tok in haystack for tok in ("academic", "curriculum", "professor", "phd", "research", "harvard", "serif", "publication")):
        return "classic"
    if any(tok in haystack for tok in ("two-column", "two column", "paracol", "multicol", "sidebar", "altacv", "twentysecond", "hipster", "moderncv")):
        return "compact"
    if any(tok in haystack for tok in ("minimal", "modern", "developer", "software", "tech", "clean")):
        return "modern"
    return "executive"


def get_template(key: str) -> str:
    """Return built-in template source, or compatible core layout when called without temp_dir."""
    cleaned = (key or "").strip().lower()
    if cleaned in TEMPLATES:
        return TEMPLATES[cleaned]["template"]
    return TEMPLATES[get_compatible_core_template_key(cleaned)]["template"]


def get_template_info(key: str) -> dict[str, Any]:
    cleaned = (key or "").strip().lower()
    if cleaned in TEMPLATES:
        return TEMPLATES[cleaned]
    meta = find_template_meta(cleaned)
    if meta:
        return dict(meta)
    return TEMPLATES["executive"]


def get_all_templates() -> dict[str, dict]:
    """Return metadata for core templates (without raw LaTeX source)."""
    return {k: {kk: vv for kk, vv in v.items() if kk != "template"}
            for k, v in TEMPLATES.items()}


def get_template_catalog() -> dict[str, Any]:
    """Return full catalog strictly from templates_index.json (never loads raw .tex)."""
    index = load_templates_index()
    built_in = [item for item in index if str(item.get("source") or "") == "built_in"]
    overleaf = [item for item in index if str(item.get("source") or "") == "overleaf"]
    if not built_in:
        built_in = [dict(CORE_TEMPLATE_META[k]) for k in TEMPLATES.keys()]
    return {
        "built_in": built_in,
        "overleaf": overleaf,
        "total": len(built_in) + len(overleaf),
    }
