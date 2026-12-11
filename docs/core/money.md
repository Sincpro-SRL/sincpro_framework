# Money and currency

Represent monetary values with a currency and explicit rounding. Choose where to split, round or convert amounts according to the accounting operation. Rate providers and effective dates are inputs of the use case.

## Where does a rounding difference come from?

Three lines can each yield a fraction of the smallest currency unit. Rounding each line before summing can produce a different invoice total from rounding the sum once. The value type carries the currency and amount. Billing must choose the rounding boundary and use it consistently for display, posting and reversal.

A numeric amount in a response does not establish a currency or conversion policy. Preserve the currency in serialization and in the persistence mapping. Test arithmetic, split remainders and reports across currencies at their appropriate boundaries.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Like a number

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

iva = total * Decimal("0.13")                         # Money('4.1925', 'BOB'): exact
assert round(iva) == Money("4.19", "BOB")             # to the currency's decimals
assert round(iva, 3) == Money("4.193", "BOB")
assert f"{iva:.2f}" == "4.19 BOB" and str(total) == "32.25 BOB"

assert total / 4 == Money("8.0625", "BOB")            # by a number: Money
assert round(price / total, 4) == Decimal("0.3256")   # by Money: its share, a Decimal
assert -price < 0 and abs(-price) == price
assert not Money("0.001", "BOB")                      # zero at BOB's two decimals
```

```python
assert Money(0.1, "BOB") + 0.2 == Money("0.3", "BOB")   # by the digits it prints: never 0.30000000000000004
assert price + 100 == Money("110.50", "BOB") and 20 - price == Money("9.50", "BOB")
assert price * 1.13 == Money("11.865", "BOB") and price == 10.5 and price > 0
assert float(iva) == 4.1925                               # out, for a chart or a library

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

### In an Entity

```python
from sqlalchemy import Column, Integer, MetaData, Numeric, Table, cast, create_engine, func, insert, select

from sincpro_framework.data_layer.orm.sqlalchemy.domain.custom_fields import TypedJson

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
