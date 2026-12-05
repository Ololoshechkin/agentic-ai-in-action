package com.example.pricing.rules;

import com.example.pricing.Money;
import com.example.pricing.Order;
import com.example.pricing.PricingRule;

/** Value-added tax, added on top of the running total. */
public final class Vat implements PricingRule {

    private final int percent;

    public Vat(int percent) {
        this.percent = percent;
    }

    @Override
    public String name() {
        return "vat";
    }

    @Override
    public Money apply(Order order, Money runningTotal) {
        return runningTotal.plus(runningTotal.percent(percent));
    }
}
