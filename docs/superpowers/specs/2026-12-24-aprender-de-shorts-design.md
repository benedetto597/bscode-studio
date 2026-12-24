# Learning from published Shorts — design

Date: 2026-12-24 · Branch: `feat/aprender-shorts` · Status: decided by Claude under Edgar's request ("que aprenda de los Shorts que le van mejor"); the merge to `main` waits for his yes.

## Goal

Real results of every published Short influence which idea is picked next, how the script is written and which waiting draft is suggested first. It keeps learning with every nightly reading, and the panel shows what was learned and why each draft is proposed.

Non-goals: promising results, publishing or scheduling anything, changing the default publishing time, learning from Instagram or Facebook (they give no comparable retention), learning from lyrics, terminal art or footage drafts (no narrated script).

## What is measured

| Word in the panel | Meaning | Source |
|---|---|---|
| se quedan | `engagedViews / views` of the **Shorts feed only** | traffic source `SHORTS` |
| ven de media | `averageViewPercentage` of the feed, capped at 100 | same row |

Only the feed counts, because viewers coming from search or from the channel page chose the video and stay longer: mixing them would reward the origin, not the Short. Raw views are never a target.

## Approaches

1. **Averages per trait.** Simple, but with 12 Shorts it turns noise into rules and mixes causes (theme and publishing time).
2. **Ask the LLM to read the results and conclude.** Flexible, but not reproducible, no confidence level, and it invents causes.
3. **Chosen: small Bayesian regression over fixed traits, in code.** Every effect starts at zero and moves only as far as the views allow; traits are fitted together, so the publishing time does not dress up as a theme. The LLM only receives the resulting hints.

## Data (migration 0005)

`short_results`, one row per Short, cumulative, refreshed every night; a missing value never overwrites a good one.

| Column | Type |
|---|---|
| `external_id` | text, PK |
| `account_key` | text |
| `feed_views`, `feed_engaged_views` | integer, NULL |
| `feed_watched_pct` | float, NULL |
| `views`, `engaged_views` | integer, NULL (all sources) |
| `watched_pct` | float, NULL (weighted by engaged views) |
| `retention` | JSON list of floats, NULL (`audienceWatchRatio`, evenly spaced from start to end) |
| `fetched_at` | UTC datetime |

Requests: one report `dimensions=video,insightTrafficSourceType` for the Shorts of the last 365 days that are among the latest `METRICS_POSTS_LIMIT` posts (60 at most), plus one retention report per Short. Read-only, same authorization as the current metrics.

## Traits

| Key | Values |
|---|---|
| `tema` | ia, algoritmos, datos, lenguajes, hardware, juegos, web, seguridad, herramientas, fundamentos, otros |
| `gancho` | como, por_que, pregunta, afirmacion |
| `largo_gancho` | corto (≤ 6 words), largo |
| `segunda_escena` | kind of the second beat |
| `guion` | corto (≤ 88 words), medio (≤ 100), largo |
| `estilo` | cajas, movimiento |
| `franja` | noche (20–4 h), manana (5–12 h), tarde (13–19 h), local time; only published Shorts |

## Model

Two outcomes per Short: `y_stay = logit((k+0.5)/(n+1))` with variance `1/(k+0.5)+1/(n-k+0.5)`, and `y_watch = ln(min(pct,100)/100)` with variance `1/k`. Bayesian linear regression with a flat intercept and a zero-mean normal prior on every trait value (sd 0.30 and 0.25). Extra spread between Shorts `tau` maximizes the marginal likelihood over 0.20–1.00 (step 0.05). A trait with a single value in the sample is left out.

`lift = effect_stay * (1 - mean_stay) + effect_watch`, the approximate relative change in "watched share per feed view". Confidence is the posterior probability of its sign:

| Level | Probability | Shorts with that value | Shorts in total |
|---|---|---|---|
| alta | ≥ 0.95 | ≥ 6 | ≥ 20 |
| media | ≥ 0.90 | ≥ 4 | ≥ 5 |
| baja | ≥ 0.70 | ≥ 3 | ≥ 5 |

A Short counts once it is 48 h old and has at least 20 feed views. Under 5 Shorts nothing is learned.

## How it influences

1. **Idea choice.** The theme's lift adds at most ±12 points to the radar score (40 points per unit of lift). The theme comes from the title: radar keywords are loose tags. Among equal scores, ideas with a known theme go first.
2. **Script.** The author receives the usable hints as hints, with their confidence, and the common leak in the second scene. The schema rules win.
3. **Trying new things.** At least one of every three batch drafts is `explorar`: it takes the known theme with the fewest scripts so far, at most 20 radar points behind the best idea, and one writing trait that was tried least. The rest are `explotar`. A draft Edgar asks for is `pedido`: hints only.
4. **Order of "Por grabar".** Best forecast first, and every third place goes to a draft that tries something never published. Without enough data the order does not change.
5. **Publishing time.** Shown as a hint next to the YouTube time. The proposed time does not change.

Every draft stores an event `learning` with its role, reasons, experiment and how many Shorts it was based on. If anything here fails, the draft is written as before.

## Panel

Page `/aprendizaje` ("Qué funciona"), linked from Publicaciones and from the draft: what seems to work with its confidence and raw numbers, where people leave, what is left to try, and the table of Shorts. The draft page shows "Por qué este borrador".

## Limits

- The twelve first Shorts share the old visual style and always open with a boxes scene, so nothing can be learned yet about those two traits.
- Traits are correlated and Shorts are few: effects are associations, not causes.
- Topic detection is a fixed word list; unknown themes fall into `otros`.
