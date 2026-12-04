---
name: check-with-code
description: Work out an exact answer with code instead of in your head. Use when a question has one right number, count, date, amount or yes/no that can be calculated, such as sums, percentages, probabilities, counting, unit conversions, dates and times, or totals from a file.
---

# Check it with code

Small models get exact answers wrong when they work them out in their head. A short script does not. One script can be wrong too, so write two that work in different ways, and trust the answer only when they agree.

## Steps

1. Say in one line what the answer is: a number, a date, a list, yes or no.
2. Write script A in Python. Use the simplest direct way: count every case, add up every row, step through every day. Print only the answer.
3. Write script B a different way: a formula instead of counting, a different library, or working backwards. Do not copy code from A.
4. Run both with `python3`. If one crashes, fix it and run it again. Do not guess the answer it would have printed.
5. Compare the two answers.
   - They agree: give the answer, and say it was checked two ways.
   - They disagree: find which one is wrong. Try a small case you can check by hand, and fix that script. Run both again.
   - Still no agreement after two tries: say so. Give both answers and what each one assumed. Do not pick one and present it as certain.
6. Show the user the answer first, then the shorter of the two scripts, so they can check it.

## Rules

- Use exact numbers where it matters: `fractions.Fraction` for fractions, `decimal.Decimal` for money, integers for counts. Do not round until the end.
- Read data from the user's file, not from memory of it.
- The scripts only calculate. They do not change, move or delete files, and they do not go online.
- A question of opinion or taste is not a sum. Answer it in words.

## Example

The user asks: "How many Fridays the 13th are there between 2026 and 2030?"

Script A steps through every day and counts:

```python
import datetime as dt
d, n = dt.date(2026, 1, 1), 0
while d <= dt.date(2030, 12, 31):
    n += d.day == 13 and d.weekday() == 4
    d += dt.timedelta(days=1)
print(n)
```

Script B checks only the 13th of each month:

```python
import datetime as dt
print(sum(dt.date(y, m, 13).weekday() == 4 for y in range(2026, 2031) for m in range(1, 13)))
```

Both print the same number, so that is the answer.
