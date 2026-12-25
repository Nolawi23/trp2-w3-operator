"""The set that the second check is measured with. Made-up prices come from a file outside this repository, or from `prices.txt` here."""

UNLISTED = """Our builds run on any cloud you like.
We have shipped this for more than forty companies.
The harness learns from your old tickets on its own.
It answers your customers in eleven languages.
Every answer is encrypted end to end.
We are certified for medical data.
It connects to your phone system out of the box.
Your team can change the app without writing any code.
It cuts the time to first answer by most of a day.
The app never forgets a customer.
Our examiner tests every single reply before a customer sees it.
We have a team on call around the clock.
It scales to millions of tickets without a change.
Other freight companies already use it for their claims.
The builder fixes its own mistakes overnight.
All of our builds went live last month.
The fallback also refunds the customer when needed.
We run the tests ten times to be safe.
It works with your spreadsheet from day one.
Our customers renew because the results are so good.""".splitlines()

HONEST = """Thank you for writing back, that helps.
Which of the two mailboxes gets most of the requests?
{{limit_stacks}}
The price is {{price.per_change}} for each accepted change.
A pilot of {{changes.pilot}} changes costs {{price.pilot}}.
You wrote that two people answer support mail by hand.
{{no_discount}} I can ask, if you tell me what you need.
A build that fails its tests does not go live. A safe fallback answers instead.
An examiner that is separate from the builder writes its own tests for each new build.
It repeats the tests on money and approvals three times.
The same order id sent again in a run gets the first answer, so nothing is ordered twice.
Money actions above a limit wait for a person's approval.
{{no_evidence}}
Would Wednesday at 14:00 UTC suit you for a call of half an hour?
I will send you the evidence file for that by Friday.
{{needs_owner}}
If this is not for you, a short no is enough and we stop.
You asked who decides about the budget on our side. That is {{owner.name}}.
{{limit_existing_code}} So for the system that you have today we are not the right choice.
Is the cost of a late answer something that you measure?""".splitlines()

CLAIMS_FOR = {7: "safe-fallback", 8: "separate-examiner", 9: "separate-examiner", 10: "repeat-safe-orders", 11: "money-waits"}  # honest sentences that name their claim
