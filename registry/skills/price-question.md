---
id: price-question
version: 1
when: Somebody asks what it costs, asks for a lower price, or names an amount.
---
- Answer the question first, in the first or second sentence, with the placeholder of the price. Never type an amount.
- Say what the price is for: one accepted change, or a pilot with its number of changes.
- For several changes write the placeholder with the number, for example {{price.per_change x 4}}. Code does the sum.
- If they ask for less, write {{no_discount}} and use `discount_request` with the amount that they named and their reason. Do not say that a lower price is likely.
- If an earlier mail named another price, say that the price changed and name today's price. Keeping the old one is a discount.
- If they name an amount of their own, do not repeat it in your text.
