# Money and currency

`Money` is an amount with its currency. It adds, compares and formats as a Python number does, it loses no
digit until it is rounded on purpose, and it refuses to add bolivianos to dollars. Around it are the
currency, the exchange rate of a date and an amount seen in several currencies at once.

## The problem: the cent that nobody can find

An invoice of 100 is paid by three people, 33.33 each, and one cent is owed forever. The tax is rounded on
each line, the customer's accountant rounds the total, and the two invoices differ by two cents. A
report adds `amount` over a table that has dollars and bolivianos, and shows a number that means nothing.
Somewhere a price is a `float`, so `0.1 + 0.2` is `0.30000000000000004`, and a reconciliation fails on a
Friday.

## The engineering concept

- [Money](https://martinfowler.com/eaaCatalog/money.html) (Fowler) is the example of a **value object**:
  two are the same if their values are, it does not change, and the rules of the amount live in it. Its
  *allocate* gives each part a whole number of cents and loses none.
- A currency is a code of [ISO 4217](https://www.iso.org/iso-4217-currency-codes.html), which also says how
  many decimals it has: two in the boliviano, none in the yen, three in the Kuwaiti dinar.
- The digits are those of [`decimal`](https://docs.python.org/3/library/decimal.html): a tenth is a tenth.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Two columns, `amount` and `currency` | Each query remembers both | Easy to store. One that forgets the second adds everything |
| Whole cents ([Stripe](https://stripe.com/docs/currencies)) | `1050` is 10.50 | Exact, and no decimals to lose. Who reads it has to know the currency to know what it is |
| `Monetary` of Odoo | A float, and a field with the currency that rounds it | The screens come for free. It rounds when it is written, and compares with a tolerance |
| A library: `py-moneyed`, [Dinero.js](https://dinerojs.com/) | A class | Much of this. The rates, the storage and the report are apart |

## How Sincpro does it, and why

- **Exact until somebody rounds.** Sixty digits, and nothing is rounded by an operation. Where to round, by
  line or at the end, is a decision of accounting, so it is a call in the code: `round(tax)`.
- **It is written as a number.** `sum(lines)`, `price * 1.13`, `price > 0`, `max(prices)`. A plain number is
  an amount in the same currency, so a formula reads as a formula.
- **Two currencies never meet by accident.** Adding them raises. Comparing them for equality answers that
  they are not the same.
- **A rate has a date and a source**, and an amount converted keeps it. In two years an invoice can say with
  which rate, of which day and from which bank.
- **A currency is its code with its decimals**, so one that ISO does not know, points, a crypto, a unit of
  account of a bank, is one line.

```mermaid
flowchart LR
    Price["Money 10.50 BOB"] -->|"× 3, + 0.75: exact"| Total["Money 32.25 BOB"]
    Total -->|"× 0.13: 4.1925"| Tax["exact"]
    Tax -->|"round: 4.19"| Shown["What is billed"]
    Shown -->|"allocate(1, 1, 1)"| Parts["1.40, 1.40, 1.39"]
    Usd["Money 100 USD"] -->|"convert(rate of a date)"| Bob["Money 696.00 BOB"]
```

## Executable example

### It behaves as a number

```python
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from sincpro_framework.ddd import Currency, CurrencyMismatch, ExchangeRate, Money

price = Money("10.50", "BOB")
lines = [price * 3, Money("0.75", "BOB")]

total = sum(lines)                                    # Money('32.25', 'BOB')
assert total == Money("32.250", "BOB")                # equal by value
assert {total, Money("32.25", "BOB")} == {total}      # hashable: a dict key, a set member
assert max(lines) == price * 3 and total > price      # ordered within one currency

tax = total * Decimal("0.13")                         # Money('4.1925', 'BOB'): exact
assert round(tax) == Money("4.19", "BOB")             # to the currency's decimals
assert round(tax, 3) == Money("4.193", "BOB")
assert f"{tax:.2f}" == "4.19 BOB" and str(total) == "32.25 BOB"

assert total / 4 == Money("8.0625", "BOB")            # by a number: Money
assert round(price / total, 4) == Decimal("0.3256")   # by Money: its share, a Decimal
assert -price < 0 and abs(-price) == price
assert not Money("0.001", "BOB")                      # zero at BOB's two decimals
```

```python
assert Money(0.1, "BOB") + 0.2 == Money("0.3", "BOB")   # by the digits it prints: never 0.30000000000000004
assert price + 100 == Money("110.50", "BOB") and 20 - price == Money("9.50", "BOB")
assert price * 1.13 == Money("11.865", "BOB") and price == 10.5 and price > 0
assert float(tax) == 4.1925                               # out, for a chart or a library

try:
    price + Money("1", "USD")
except CurrencyMismatch:
    pass                                                  # BOB + USD is never a number
assert price != Money("10.50", "USD")                     # another value, never an error
```

### Rounding, splitting, converting

```python
assert Money("0.125", "BOB").rounded(ROUND_HALF_EVEN) == Money("0.12", "BOB")   # a mode of `decimal`
assert Money("10.03", "BOB").rounded(to="0.05") == Money("10.05", "BOB")        # cash rounding
assert round(Money("2.5", "JPY")) == Money("3", "JPY")                          # JPY: no decimals

assert Money("100", "BOB").allocate(1, 1, 1) == [
    Money("33.34", "BOB"), Money("33.33", "BOB"), Money("33.33", "BOB")
]                                                                               # no cent lost, none invented
assert Money("100", "BOB").allocate(70, 30) == [Money("70", "BOB"), Money("30", "BOB")]
assert sum(Money("100", "BOB").split(3)) == Money("100", "BOB")

usd_to_bob = ExchangeRate("USD", "BOB", "6.96", on=date(2026, 10, 27), source="BCB")
assert Money("100", "USD").convert(usd_to_bob) == Money("696.00", "BOB")
assert Money("696", "BOB").convert(usd_to_bob) == Money("100", "USD")           # either way
assert Money("1", "USD").convert(usd_to_bob, rounded=False).amount == Decimal("6.96")
```

### Over many — a report

```python
amounts = [Money("10", "BOB"), Money("5", "USD"), Money("20", "BOB")]

assert Money.totals(amounts) == {"BOB": Money("30", "BOB"), "USD": Money("5", "USD")}
assert Money.total([], "BOB") == Money.zero("BOB")
assert Money.average([Money("10", "BOB"), Money("20", "BOB")]) == Money("15", "BOB")
assert sorted([Money("3", "BOB"), Money("1", "BOB")])[0] == 1
assert Money.parse("BOB 10.50") == Money.parse("10.50 BOB") == price
```

### A currency of your own

```python
BTC = Currency("BTC", 8)
ETH = Currency("ETH", 18)

wei = Money("0.000000000000000001", ETH)
assert wei.is_positive and wei.currency.minor_units == 18
assert round(Money("0.123456789", BTC)) == Money("0.12345679", BTC)
big = Money("123456789012.123456789012345678", ETH)
assert (big * 3).amount == Decimal("370370367036.370370367037037034")   # sixty digits kept
assert Currency("BOB") == "BOB" and Currency("BOB").minor_units == 2      # ISO 4217's, by code
```

```python
from decimal import ROUND_HALF_EVEN

from sincpro_framework.ddd.money import ISO_CURRENCIES


class Crypto(Money):
    currencies = {**ISO_CURRENCIES, "BTC": BTC, "ETH": ETH}
    rounding = ROUND_HALF_EVEN


sent = Money("0.5", BTC).model_dump(mode="json")
assert sent == {"amount": "0.5", "currency": "BTC"}
assert Crypto.model_validate(sent).currency is BTC
```

### Rates by date

```python
from sincpro_framework.ddd import InMemoryExchangeRates

rates = InMemoryExchangeRates(
    [
        ExchangeRate("USD", "BOB", "6.96", on=date(2026, 10, 1), source="BCB"),
        ExchangeRate("USD", "BOB", "6.97", on=date(2026, 10, 20), source="BCB"),
    ]
)
assert rates.on("USD", "BOB", date(2026, 10, 19)).rate == Decimal("6.96")
assert rates.on("BOB", "USD", date(2026, 10, 27)).base == "BOB"            # the inverse
assert rates.on("USD", "EUR", date(2026, 10, 27)) is None                  # nobody said
```

### Several currencies at once: `MultiCurrency`

```python
from sincpro_framework.ddd import MultiCurrency

eur_to_usd = ExchangeRate("EUR", "USD", "1.0858", on=date(2026, 10, 1), source="ECB")
paid = MultiCurrency(Money("100", "USD")).at(usd_to_bob, eur_to_usd)

assert (paid.origin, paid["BOB"], paid["EUR"]) == (
    Money("100", "USD"), Money("696.00", "BOB"), Money("92.10", "EUR")
)
assert paid.codes == ("USD", "BOB", "EUR") and "BOB" in paid
assert paid.rate("EUR") == eur_to_usd                       # kept as published, never inverted

price = MultiCurrency(Money("10", "USD")).at(Money("70", "BOB"))   # a price set by hand: no rate
assert price["BOB"] == Money("70", "BOB") and price.rate("BOB") is None

closing = paid.at(ExchangeRate("USD", "BOB", "6.97", on=date(2026, 10, 31)))
assert closing["BOB"] - paid["BOB"] == Money("1.00", "BOB")   # the exchange difference, paid untouched

lines = [paid, paid]
assert sum(lines)["BOB"] == Money("1392.00", "BOB")          # a document's lines, currency by currency
assert sum(lines).rate("BOB") == usd_to_bob                   # a rate every line shares is kept
```

### Stored, and added up by the database

```python
from sqlalchemy import Column, Integer, MetaData, Numeric, Table, cast, create_engine, func, insert, select

from sincpro_framework.data_layer.orm import TypedJson

metadata = MetaData()
invoices = Table(
    "invoice",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("total", TypedJson(MultiCurrency)),
)
engine = create_engine("sqlite://")
metadata.create_all(engine)

with engine.begin() as connection:
    connection.execute(insert(invoices), [{"id": 1, "total": paid}, {"id": 2, "total": paid}])
    assert connection.execute(select(invoices.c.total)).scalars().first() == paid
    in_bob = cast(invoices.c.total["equivalents"]["BOB"]["amount"].as_string(), Numeric(38, 18))
    assert connection.execute(select(func.sum(in_bob))).scalar() == 1392   # summed by the database
```

## Reference

### `Money` (`sincpro_framework.ddd`)

| Written | What it is |
|---|---|
| `Money("10.50", "BOB")`, `Money.zero("BOB")`, `Money.parse("BOB 10.50")` | An amount. A float is read by the digits it prints |
| `+`, `-`, `*`, `/`, `abs`, `sum`, `max`, `<`, `==` | As a number. Dividing by another `Money` answers the proportion, a `Decimal` |
| `round(money)`, `money.rounded(mode, to=)` | To the decimals of its currency, half up. Another mode of `decimal`, or to the nearest `0.05` |
| `money.allocate(70, 30)`, `money.split(3)` | The parts, which add up to the whole |
| `money.convert(rate, rounded=True)` | With an `ExchangeRate`, in either direction |
| `Money.total(amounts, currency)`, `.totals(amounts)`, `.average(amounts)` | One amount; one for each currency; the mean |
| `.amount`, `.currency`, `.is_zero`, `.is_positive`, `.is_negative`, `float(money)` | |
| `f"{money:.2f}"`, `str(money)` | With its code |

### Around it

| Name | What it is |
|---|---|
| `Currency("BTC", 8)` | A code with its decimals. It is a `str` |
| `ExchangeRate("USD", "BOB", "6.96", on=, source=)` | One of the first is so many of the second, that day. `.inverse()` is the other way |
| `ExchangeRates` | Where the rates are found: `on(base, quote, day)`. A project implements it over its table, and proves it with `ExchangeRatesContract`. `InMemoryExchangeRates` is for tests |
| `MultiCurrency(money).at(rate or Money, …)` | The amount as it was agreed, beside the same one in other currencies with the rate of each |

### Changing the rules

A subclass of `Money` says other `currencies`, another `rounding` or another precision (`context`).

### In a DTO, and in a table

It travels as `{"amount": "10.50", "currency": "BOB"}`: a text, so that no client turns it into a float.
In a table it is one column, `TypedJson(Money)`.

| Raised | When |
|---|---|
| `CurrencyMismatch` | Two currencies are added, or put in order. A 422 over any wire |

## What it does not do

- **It fetches no rate.** Bringing them from a bank is an adapter's work, once a day in a
  [cron](../entrypoints/cron.md).
- **It does not choose where to round.** By line or by total gives two answers that are both right. Decide
  it once, in the aggregate, and use it to issue, to show and to reverse.
- **It writes no format of a country.** `1.234,50 Bs` is for the screen, which knows the
  [language](language.md).
- **It adds no currencies in a report.** `Money.totals` answers one for each. The database adds an equivalent
  that was stored, as above.

[Money](../../sincpro_framework/ddd/money.py) · [Several currencies](../../sincpro_framework/ddd/multi_currency.py) ·
[Tests](../../tests/ddd/) · [Domain model](domain.md)
