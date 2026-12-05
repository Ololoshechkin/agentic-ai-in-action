package com.example.pricing.rules;

import com.example.pricing.Money;
import com.example.pricing.Order;
import com.example.pricing.PricingRule;
import com.example.pricing.Tier;

/** A percentage off the running total for GOLD customers. */
public final class GoldTierDiscount implements PricingRule {

    private final int percent;

    public GoldTierDiscount(int percent) {
        this.percent = percent;
    }

    @Override
    public String name() {
        return "gold-tier";
    }

    @Override
    public Money apply(Order order, Money runningTotal) {
        if (order.customer().tier() != Tier.GOLD) {
            return runningTotal;
        }
        return runningTotal.minus(runningTotal.percent(percent));
    }
}
