*1. Product scoping per user*
"Each user should only be able to analyze data on products related to him." The dataset has no link between the assistant's (internal) users and products. How should a user's products be defined?
- a) By department + category (e.g. "Women / Dresses") – an exec owns one or more of the 36 department/category pairs
- b) By brand – a user is tied to one or more of ~2,750 brands (suggests external brand partners rather than internal execs)
- c) By distribution center – a regional/ops exec owns one of the 10 DCs
- d) Other
Should there also be an unrestricted role (CEO/admin) that sees all products?

*2. PII definition and customer-level output*
The `users` table contains names, email, street address, postal code and lat/long. I'll treat these as PII and never display them. Please confirm the boundaries:
- Are quasi-identifiers (age, gender, city, state, country) OK to show? Always, or only in aggregates (e.g. with a minimum group size)?
- The brief asks for "top customers" analysis. How should individual customers be identified in output: by internal `user_id`, by a pseudonymous label (e.g. "Customer #1"), or not at all (aggregates only)?
- Should `user_id` / `order_id` themselves count as sensitive?

*3. Saved Reports: "Client X" and ownership*
The brief's example is "Delete all reports mentioning Client X", but the dataset has no notion of clients. Please clarify:
- What is "Client X": a brand, an external business partner, a customer, a user of the assistant, or any free-text name that appears in a report?
- Who can see a saved report: only its author, or a whole team? Since users may delete only their own reports, can they still see (but not delete) other people's?
- Should an admin be able to delete anyone's reports?

*4. Golden Bucket updates*
I plan to grow the Golden Bucket through a review loop: well-rated agent interactions become candidate trios, and an analyst approves them before they're used for retrieval. Is a human review step acceptable (and is there analyst capacity for it), or should only analyst-authored trios ever enter the bucket?

*5. Scale and constraints for the production design*
To size the HLD realistically:
- Roughly how many executives will use the assistant, and how many questions per day at peak?
- Is there a cloud preference, or is GCP fine, given BigQuery and Gemini are already in the picture?
- Are there data residency or compliance constraints (e.g. EU-only, GDPR, SOC 2)?
- What response time is acceptable for a typical question: a few seconds, or up to a minute for complex multi-step analysis?

*6. Business metric definitions*
Orders and items have statuses Complete, Shipped, Processing, Cancelled and Returned, and there is no subscription data. Are there canonical definitions the agent should follow?
- Revenue: which statuses count (e.g. exclude Cancelled and Returned)? Gross `sale_price`, or margin (`sale_price - cost`)?
- Churn: how should it be defined (e.g. a customer with no purchase in the last N days)? What N?
- Are there other KPIs execs commonly ask about (AOV, return rate, repeat purchase rate) with agreed definitions?

*7. Authentication in the prototype*
Product scoping and report ownership both depend on knowing who the user is and what role they have. For the CLI prototype, I plan to simulate authentication: the user is selected at startup (e.g. `--user alice`) from a config file that defines each user's role and product scope. In the production design this would be replaced by real SSO (e.g. Google Workspace / an IdP) with roles mapped from groups. Is simulated auth acceptable for the prototype?

*8. Failure handling and cost limits*
The brief asks for self-correction "without inflating costs" and resilience to API/3rd-party downtime. To design this properly:
- Is there a cost budget to design against, e.g. a max cost per question or a monthly cap for LLM + BigQuery spend? Should it apply per user, per team, or organization-wide, and should admins be able to adjust it (e.g. a higher limit for the CEO)?
- Is there an availability target (e.g. 99.5% during business hours)?
- For multi-step analyses and reports, if one step fails after retries, is a partial answer (with the gap clearly flagged) preferred over no answer?
