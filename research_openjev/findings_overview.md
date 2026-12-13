# OpenJEV / OpenJev — Research Findings

*Research date: 2026-09-23. Method: 5 web searches (snippets only; no pages fully scraped).*

## Headline conclusion

**"OpenJEV" is not one coherent product.** The name is shared by at least three unrelated things, plus a swarm of community clones that appeared within days of TypeSafe's Jev launch (Sep 15, 2026). The three properties named in the brief (`openjev.sh`, `openjev.com`, `huggingface.co/openjev/openjev`) belong to **different projects**, and one of them has already rebranded away from the OpenJev name.

---

## 1. The properties named in the brief

### `openjev.sh` — hosted API/docs site (NOT open-weights)

- Tagline: *"OpenJEV — Intelligence layer. Classify, route, score, and rank with **TypeSafe's Jev model**. Try the playground or integrate the API. **No token ownership required.**"* (https://openjev.sh/)
- Advanced docs page states plainly: *"Jev is TypeSafe AI's model. **OpenJEV is unlimited public Jev, funded by $JEV.**"* (https://openjev.sh/docs/advanced)
- Docs position it as a gateway/wrapper around TypeSafe's proprietary hosted Jev — i.e. free/unlimited public access to the *official* Jev model, apparently financed by a **`$JEV` crypto token**. "No token ownership required" reads as an answer to the obvious paywall objection: you don't need to hold the token to call it.
- Other pages: quickstart docs (https://openjev.sh/docs), use cases (https://openjev.sh/use-cases) — classification, routing, scoring, guardrails, lead scoring.
- **Openness status:** This is an API/access offering, not model weights. Whether it is authorized by TypeSafe is not stated in the snippets; the framing "unlimited public Jev, funded by $JEV" suggests an independent token-funded proxy rather than an official TypeSafe channel. **Unverified — flag as a risk.** No pricing tier page found; the pitch is "unlimited / free" rather than a rate card. Waitlist status: no waitlist mentioned (contrast with TypeSafe's own early-access waitlist).

### `openjev.com` — browser demo (rebranded to "SemIf")

- Now titled **"SemIf — local decisions in your browser"** (https://openjev.com/)
- Explicit disclaimer on the page: *"**Independent research project. Formerly called OpenJev. Not affiliated with or endorsed by TypeSafe. No infringement is intended.**"*
- What it does: loads open models (default MiniCPM5 2B; Qwen3 0.6B for phones; Qwen3.5 4B for accuracy) fully client-side via **wllama + GGUF quantization**, and compares two inference methods on your own GPU:
  1. **Direct readout** — softmax over the displayed option tokens only (Jev-style).
  2. **Token-by-token generation** — model writes the same distribution as JSON.
- Benchmark table on the page: local models score 44–84% balanced accuracy vs. **published Jev 88.3%**; the site explicitly says *"**None is claimed to match Jev.**"* Inputs never leave the browser; no backend, no waitlist.
- GitHub repo `TheoLeeCJ/openjev` (MIT, ~1.1k stars, created 2026-09-16) has been **renamed to `TheoLeeCJ/SemIf`**; old URL redirects (per systemonemodels.org project listing, which also credits it ~2.2k stars across listings). Positioning: *"Can we run something like Jev on a 3090 at home?"* — baseline using Qwen3.5-4B reading typed option logits in one forward pass; explicitly *"reproduces that interface pattern with open models; it does not reproduce Jev's undisclosed model or training."*

### `huggingface.co/openjev/openjev` — open-weights model

- Model card snippet: *"**OpenJev is an open-weights decision model.** You describe the decision in plain words at request time, with your own labels, and it answers with a [structured decision]."* (https://huggingface.co/openjev/openjev)
- Mechanism (from the same card): *"A language model computes a score for every possible next token before it writes anything. OpenJev gives each of your options a letter, asks the [model to score those letters]…"* — i.e. option-letter logit readout, the same direct-readout trick as the browser demo.
- Team/licensing/size: **not captured in search snippets** — no org description, license, or parameter count retrieved. Treat as unknown pending a direct fetch.

---

## 2. TypeSafe's Jev (the thing being "opened")

- **What:** Jev is TypeSafe AI's first "System One model" — a decision model that takes *state* + typed questions and returns typed, calibrated answers (`noul` yes/no, `choice`, `score`) instead of free text. Positioned as *"Decisions not strings"* — software-native intelligence for routing, classification, scoring, guardrails inside agent pipelines.
- **Origin:** Founded by **Diogo Almeida** (@CompleteSkeptic), who *"helped build the methods that made language models useful at following instructions… the research behind ChatGPT"* — 2 years in stealth, launched **Sep 15, 2026**. Company: **TypeSafe AI, San Francisco** (typesafe.ai). Tracxn lists stage as "Unfunded" but that is likely stale given the launch. (https://typesafe.ai/blog/introducing-system-one-models-and-jev)
- **Tech claims:** new architecture + parallel sampler + training method called **RLCD (Reinforcement Learning for Calibrated Decisions)**; single forward pass scores all options (no autoregressive decode); ~194× faster / ~445× cheaper than LLMs on workflow evals; $0.042/M input tokens, free outputs; 70–500ms latency.
- **Access:** API-only, **early-access waitlist** on typesafe.ai, keys via console.typesafe.ai; no downloadable weights, cannot self-host. Also exposed via OpenRouter, Vercel AI Gateway, Cloudflare AI. Endpoint: `POST https://api.typesafe.ai/v1/systemone`. (https://docs.typesafe.ai/introduction, https://jevtypesafe.org/docs/jev-sdk)

## 3. Relationship of OpenJev(s) to Jev

No single relationship — by project:

| Project | Relationship to TypeSafe Jev |
|---|---|
| **openjev.sh** | Hosted gateway *to* TypeSafe's Jev ("unlimited public Jev, funded by $JEV"). Wrapper/access layer, not a reimplementation. Affiliation unclear. |
| **openjev.com / SemIf** (TheoLeeCJ) | Independent reproduction of the *interface pattern* (direct option-logit readout) on open models. Explicitly not affiliated, not a fork (Jev weights are closed). MIT-licensed. |
| **HF `openjev/openjev`** | Standalone open-weights decision model using the letter/option-logit readout trick. Provenance unknown from snippets. |
| **razorback16/openjev** | Open Jev-compatible *server* on **DiffusionGemma 26B-A4B (Apache-2.0)** via vLLM/MLX — speaks the **same wire API as Jev** so TypeSafe SDKs work unchanged; deliberately documents behavior differences (max 128 choice options vs Jev's 255, chunked reads, etc.). |
| **AlexWortega/openjev** | Qwen3.5-4B fine-tuned as an NLI cross-encoder ("Jev-shaped" reranker/classifier), MIT. |
| **zhangcy122/OpenJev, xingwudao/OpenJev, Heman10x-NGU/Verdict, nico-martin/open-jev (npm)** | Various community clones/frameworks/mock servers; xingwudao's is mock-only with no model. Heman10x's "openJev-verdict-2.0" claims 77.10% accuracy beating Jev's 72.70% on a LocalLLaMA/typed-decisions benchmark (claims unverified). |
| explainx.ai (2026-09-19) | Reports **six Jev clones shipped in 48 hours**: OpenJev, Laya, Bespoke Nimble, Jevlike, Kev-0.5B, DiffusionGemmaJev. |

**Bottom line:** OpenJev is a *category name* adopted independently by many actors, not a fork of Jev (impossible — Jev's weights/code are closed). Relationship types: API proxy (openjev.sh), independent reimplementation of the pattern (SemIf, razorback16), and open-weights models trained to behave Jev-like (HF, AlexWortega, Verdict).

## 4. Positioning / audience

- **Problem solved:** Jev-style System One models replace brittle LLM "structured output + parse" loops with direct, calibrated, typed decisions for software (routing, classification, scoring, guardrails) at millisecond latency and ~$0.042/M input tokens.
- **OpenJev audience:** developers who want Jev's capability **without TypeSafe's waitlist/API-key gate** — via a free hosted proxy (openjev.sh), self-hosted wire-compatible servers (razorback16), local GPU baselines (SemIf/TheoLeeCJ), or downloadable weights (HF).
- **Common disclaimers:** nearly every project states *"not affiliated with or endorsed by TypeSafe; no infringement intended"* — suggesting trademark/legal caution around the "Jev" name.

## 5. Licensing, team, funding

| Entity | License | Team | Funding |
|---|---|---|---|
| openjev.sh | unknown (service, not repo) | unknown; **"$JEV" token-funded** | implied crypto/token treasury; no rate card |
| openjev.com / SemIf | MIT (GitHub) | TheoLeeCJ (independent) | none stated |
| HF openjev/openjev | **unknown — not in snippets** | HF org "openjev", unknown | unknown |
| razorback16/openjev | repo license not captured; runs Apache-2.0 DiffusionGemma | individual | none stated |
| TypeSafe (Jev, for context) | closed, API-only | Diogo Almeida (ex-OpenAI), SF | Tracxn: "Unfunded" (likely stale) |

## 6. Open questions / gaps

1. **Is openjev.sh authorized by TypeSafe?** "Unlimited public Jev funded by $JEV" reads like an unofficial free proxy — needs direct scrape of openjev.sh/about/terms to confirm, and is a legal/ToS red flag if unauthorized.
2. **Who runs the HF `openjev` org**, what license/size is the model? Needs a direct fetch of huggingface.co/openjev/openjev.
3. **$JEV token**: chain, market cap, who issues it — not researched (out of the 5-search budget).
4. Accuracy/benchmark claims (esp. Verdict 2.0 beating Jev) are self-reported and unaudited.
5. Search results include SEO-clone noise (jevtypesafe.org, jevtypesafeai.com, jevai.wiki are independent guide sites, not official).

## Source URLs

- https://openjev.sh/ — OpenJEV API home ("Intelligence layer")
- https://openjev.sh/docs/advanced — "OpenJEV is unlimited public Jev, funded by $JEV"
- https://openjev.sh/docs, https://openjev.sh/use-cases
- https://openjev.com/ — SemIf (formerly OpenJev) browser demo
- https://huggingface.co/openjev/openjev — open-weights model card
- https://github.com/TheoLeeCJ/openjev (→ TheoLeeCJ/SemIf) — MIT, RTX 3090 baseline
- https://github.com/razorback16/openjev — Jev-wire-compatible server on DiffusionGemma
- https://github.com/zhangcy122/OpenJev, https://github.com/xingwudao/OpenJev, https://github.com/Heman10x-NGU/Verdict-open-jev, https://github.com/nico-martin/open-jev (npm `open-jev`)
- https://huggingface.co/AlexWortega/openjev — Qwen3.5 NLI cross-encoder, MIT
- https://typesafe.ai/ , https://typesafe.ai/blog/introducing-system-one-models-and-jev, https://docs.typesafe.ai/introduction — official Jev
- https://jevtypesafe.org/docs/jev-sdk — Jev access/pricing (waitlist, $0.042/Mtok, API-only)
- https://explainx.ai/blog/openjev-browser-jev-clone-open-models-2026 — "six Jev clones in 48 hours"
- https://systemonemodels.org/examples/projects/ — project directory listing openjev/SemIf
- https://hyper.ai/en/stories/6c6b07628e176e3f5d065dc75b1f3646 — OpenJev browser coverage
