package com.example.pricing.rules;

import com.example.pricing.Money;
import com.example.pricing.Order;
import com.example.pricing.PricingRule;

/** A flat amount off the running total when the order carries the coupon code. */
public final class WelcomeCoupon implements PricingRule {

    private final String code;
    private final Money amount;

    public WelcomeCoupon(String code, Money amount) {
        this.code = code;
        this.amount = amount;
    }

    @Override
    public String name() {
        return "welcome-coupon";
    }

    @Override
    public Money apply(Order order, Money runningTotal) {
        if (order.couponCode().filter(code::equalsIgnoreCase).isEmpty()) {
            return runningTotal;
        }
        Money discounted = runningTotal.minus(amount);
        return discounted.isNegative() ? Money.ZERO : discounted;
    }
}
