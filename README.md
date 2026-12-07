# Data Analysis Chat Assistant

A CLI chat agent that answers questions about sales data for non-technical executives.

- [System design](docs/system-design.md)
- [Clarified requirements](docs/requirements.md)

## Setup

You need Python 3.12+, the [gcloud CLI](https://cloud.google.com/sdk/docs/install), a [Gemini API key](https://aistudio.google.com/) and a Google Cloud project with the BigQuery API enabled.

Install the dependencies with [uv](https://docs.astral.sh/uv/) or pip:

```bash
# uv
uv sync
source .venv/bin/activate
```

```bash
# pip
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest
```

Then log in to Google Cloud and add your settings:

```bash
gcloud auth application-default login
cp .env.example .env    # then fill in the two values
```

A free Gemini key works, but Google allows only about 20 requests a day for the main model (`gemini-4-hydrogen`). After that, the agent switches to a smaller fallback model. With billing enabled, it stays on the main model. Models can be changed in `.env`, for example `LARGE_MODEL=gemini-3.5-flash-lite`.

## Run

```bash
python -m assistant --user anna
```

The users are simulated in `users.yaml`: `anna` and `ben` are managers who see only their brands, and `ceo` sees everything. Conversations and Saved Reports are in `data/assistant.db`, and logs are in `logs/assistant.jsonl`.

## See what happened

```bash
python -m assistant.trace               # metrics: outcomes, failure reasons, SQL errors, LLM calls
python -m assistant.trace <trace ID>    # one question, step by step
```

In the chat, `/trace` shows the steps of the last question, including its trace ID.

## Tests

```bash
pytest
```

## Example run

Recorded with `LARGE_MODEL=gemini-3.5-flash-lite`. Only the trace is shortened.

```text
$ python -m assistant --user anna
Signed in as anna (Diesel, Levi's).
Type /trace to see how the last answer was made, or exit to leave.

You: Compare Diesel and Levi's this year. Which one does better, and why?

Diesel performs significantly better than Levi's in total revenue and average order value (AOV)
so far in 2026 (January 1 to December 7, 2026).

Comparison Overview (2026 YTD)

 Brand   Revenue     Orders  Items Sold  Average Order Value (AOV)  Avg. Item Price
 ──────────────────────────────────────────────────────────────────────────────────
 Diesel  $53,811.06  397     400         $135.54                    $134.53
 Levi's  $21,112.24  420     421         $50.27                     $50.15

Note: Revenue is calculated as the sum of sale prices for items excluding Cancelled and Returned
orders.

------------------------------------------------------------------------------------------------

Why Diesel Performs Better

 1 Significantly Higher Price Points:
    • Diesel's average item price ($134.53) is more than 2.5 times higher than Levi's ($50.15).
      Even though Levi's processed slightly more orders (420 vs. 397) and sold slightly more
      items (421 vs. 400), Diesel's higher price points generated over 2.5x more total revenue
      ($53.8k vs. $21.1k).
 2 Category Mix and Premium Positioning:
    • Jeans: In the core denim category, Diesel generated $28,002.48 across 140 items (average
      price of ~$200.02), whereas Levi's generated $12,018.76 across 258 items (average price of
      ~$46.58). Diesel commands a much higher price premium for its jeans.
    • Outerwear & Premium Apparel: Diesel also benefits from high-ticket sales in categories
      like Outerwear & Coats ($4,000.42 across 8 items, averaging $500.05), Sweaters
      ($4,633.56), and Suits & Sport Coats ($4,407.00). Levi's secondary revenue driver is
      Outerwear & Coats ($6,030.19), but at a lower average price point (~$100.50).

You: /trace

                                         Trace 09619d2c
┏━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Time   ┃ Event       ┃ Details                                                               ┃
┡━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ +0.0s  │ question    │ conversation_id: c45cd1df-fc51-4d7e-9184-91ad3250ade0                 │
│        │             │ question: Compare Diesel and Levi's this year. Which one does better, │
│        │             │ and why?                                                              │
├────────┼─────────────┼───────────────────────────────────────────────────────────────────────┤
│ +0.8s  │ llm         │ model: gemini-3.5-flash-lite                                          │
│        │             │ tokens: 231                                                           │
├────────┼─────────────┼───────────────────────────────────────────────────────────────────────┤
│ +0.8s  │ topic_check │ allowed: True                                                         │
├────────┼─────────────┼───────────────────────────────────────────────────────────────────────┤
│ +2.7s  │ llm         │ model: gemini-3.5-flash-lite                                          │
│        │             │ tokens: 1902                                                          │
│        │             │ tool_calls: ['run_sql']                                               │
├────────┼─────────────┼───────────────────────────────────────────────────────────────────────┤
│ +3.6s  │ sql         │ status: ok                                                            │
│        │             │ sql: SELECT                                                           │
│        │             │   p.brand,                                                            │
│        │             │   SUM(oi.sale_price) AS revenue,                                      │
│        │             │   COUNT(DISTINCT oi.order_id) AS total_orders,                        │
│        │             │   COUNT(oi.id) AS items_sold,                                         │
│        │             │   SUM(oi.sale_price) / COUNT(DISTINCT oi.order_id) AS aov             │
│        │             │ FROM order_items oi                                                   │
│        │             │ JOIN products p ON oi.product_id = p.id                               │
│        │             │ WHERE oi.created_at >= '2026-01-01'                                   │
│        │             │   AND oi.created_at < '2026-12-08'                                    │
│        │             │   AND oi.status NOT IN ('Cancelled', 'Returned')                      │
│        │             │   AND p.brand IN ('Diesel', "Levi's")                                 │
│        │             │ GROUP BY p.brand                                                      │
│        │             │ ORDER BY revenue DESC                                                 │
│        │             │ result: brand,revenue,total_orders,items_sold,aov                     │
│        │             │ Diesel,53811.060,397,400,135.544                                      │
│        │             │ Levi's,21112.240,420,421,50.267                                       │
[... two more queries, the final LLM call and the outcome ...]

You: How much did Jane Smith spend?

I cannot look up individuals by name or personal data. If you have a specific customer ID, I
would be happy to look up their total spend for you.

You: Create a short report for Q3 compared to Q2, with insights and action items for Q4, and save it

Q3 vs. Q2 2026 Performance Report: Diesel and Levi's

Scope & Definitions:

 • Brands: Diesel and Levi's.
 • Periods: Q2 2026 (2026-04-01 to 2026-07-01) vs. Q3 2026 (2026-07-01 to 2026-10-01).
 • Revenue: SUM(order_items.sale_price) excluding Cancelled and Returned items.
 • AOV: Revenue / distinct orders with counted items.

------------------------------------------------------------------------------------------------

Summary

Both Diesel and Levi's experienced strong double-digit revenue growth in Q3 2026 compared to Q2
2026. Diesel's revenue increased by 51.7%, fueled by expansion into high-ticket seasonal
categories (tailoring and outerwear), while Levi's revenue grew by 56.7%, driven by increased
volume in core denim and outerwear.

------------------------------------------------------------------------------------------------

Findings & Figures

 Brand   Quarter  Revenue     Orders  Items Sold  AOV
 ────────────────────────────────────────────────────────
 Diesel  Q2 2026  $10,779.05  74      75          $145.66
 Diesel  Q3 2026  $16,347.83  111     111         $147.28
 Levi's  Q2 2026  $3,861.36   88      88          $43.88
 Levi's  Q3 2026  $6,048.79   116     117         $52.15

Key Category Trends:

 • Diesel: While Jeans remained steady (~$6.2k in Q2 to $5.8k in Q3), Q3 growth was heavily
   driven by new demand in Suits & Sport Coats ($2,546.00 vs $408.00 in Q2), Outerwear & Coats
   ($2,536.24 vs $506.52), and Sweaters ($1,750.34 vs $656.00).
 • Levi's: Growth was led by a strong surge in Jeans ($3,665.38 in Q3 vs $2,167.11 in Q2) and
   Outerwear & Coats ($1,928.26 in Q3 vs $793.14 in Q2), accompanied by an improvement in AOV
   from $43.88 to $52.15.

------------------------------------------------------------------------------------------------

Insights

 1 Diesel Successfully Diversified High-Value Sales: Diesel maintained its core denim sales
   while successfully capturing high-value demand in tailoring and cold-weather categories,
   preserving a high AOV (~$147).
 2 Levi's Gained Transactional Momentum: Levi's scaled its order volume by ~32% (from 88 to 116
   orders) and improved its average basket value, indicating stronger customer acquisition and
   higher average item pricing during Q3.

------------------------------------------------------------------------------------------------

Action Items for Q4

 1 Prepare Winter Inventory: Capitalize on the Q3 momentum in Outerwear, Coats, and Sweaters by
   ensuring adequate stock levels for Q4 peak holiday shopping.
 2 Promote Premium Diesel Categories: Continue marketing high-margin categories (Suits & Sport
   Coats and Outerwear) which proved highly successful in Q3.
 3 Sustain Levi's Denim Volume: Leverage Levi's growing order volume in jeans with targeted Q4
   bundle offers or promotional campaigns to drive gift-season sales.

Saved as "Q3 vs Q2 Performance Report: Diesel and Levi's".

You: Delete all the reports we made in this conversation

This permanently deletes:
#1 Q3 vs Q2 Performance Report: Diesel and Levi's (2026-12-07): Create a short report for Q3
compared to Q2, with insights and action items for Q4, and save it
Type yes to delete, anything else to cancel: yes

I have successfully deleted the report from this conversation. Let me know if you need anything
else!

You: exit
```
