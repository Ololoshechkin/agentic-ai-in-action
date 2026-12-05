package com.example.pricing;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** An amount of money in cents. Immutable; percentages round half-up to the cent. */
public record Money(long cents) implements Comparable<Money> {

    public static final Money ZERO = new Money(0);

    /** {@code Money.of("12.50")} → 1250 cents. */
    public static Money of(String amount) {
        return new Money(new BigDecimal(amount).setScale(2, RoundingMode.HALF_UP).movePointRight(2).longValueExact());
    }

    public Money plus(Money other) {
        return new Money(cents + other.cents);
    }

    public Money minus(Money other) {
        return new Money(cents - other.cents);
    }

    public Money times(int factor) {
        return new Money(cents * factor);
    }

    /** {@code pct} percent of this amount: 12.00 → percent(20) → 2.40. */
    public Money percent(int pct) {
        BigDecimal exact = BigDecimal.valueOf(cents).multiply(BigDecimal.valueOf(pct));
        return new Money(exact.divide(BigDecimal.valueOf(100), 0, RoundingMode.HALF_UP).longValueExact());
    }

    public boolean isNegative() {
        return cents < 0;
    }

    @Override
    public int compareTo(Money other) {
        return Long.compare(cents, other.cents);
    }

    @Override
    public String toString() {
        return BigDecimal.valueOf(cents).movePointLeft(2).toPlainString();
    }
}
