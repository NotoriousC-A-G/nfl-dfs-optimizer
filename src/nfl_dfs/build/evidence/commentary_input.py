"""Load both captured-article archives as `ArticleDoc`s for `build_evidence_packets(..., articles=...)`.

Every build entry point (render_evidence_packets, run_llm_stages, build_pool_lineups) calls this, so all of them see the same archive;
run `rotogrinders_article_capture.py` and `footballguys_article_capture.py` first (docs/runbooks/week-build.md).
"""

from __future__ import annotations

from nfl_dfs.build.evidence.commentary import ArticleDoc
from nfl_dfs.storage.footballguys_article_store import read_all_articles as _read_fbg
from nfl_dfs.storage.rotogrinders_article_store import read_all_articles as _read_rg


def load_article_docs() -> list[ArticleDoc]:
    docs = [ArticleDoc("Footballguys", a.slug, a.title, a.author, a.published_date, a.text) for a in _read_fbg()]
    docs += [
        ArticleDoc("RotoGrinders", a.slug, a.title, a.author, a.published_date, a.text, is_gated=a.is_gated, platform_mixed=a.platform_mixed)
        for a in _read_rg()
    ]
    return docs
