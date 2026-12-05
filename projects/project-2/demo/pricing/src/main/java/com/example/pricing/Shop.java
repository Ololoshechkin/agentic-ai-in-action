package com.example.pricing;

import com.example.pricing.rules.GoldTierDiscount;
import com.example.pricing.rules.Vat;
import com.example.pricing.rules.WelcomeCoupon;

/** Wiring: the shop's rules in the order they must be applied. */
public final class Shop {

    private Shop() {
    }

    public static RuleRegistry defaultRules() {
        // Discounts and coupons come off before VAT is added on top.
        return new RuleRegistry()
                .register(new GoldTierDiscount(10))
                .register(new WelcomeCoupon("WELCOME5", Money.of("5.00")))
                .register(new Vat(20));
    }

    public static PricingEngine defaultEngine() {
        return new PricingEngine(defaultRules());
    }

    public static void main(String[] args) {
        Customer alice = new Customer(1, "Alice", Tier.GOLD);
        Order order = Order.of(alice,
                        new LineItem("book", 2, Money.of("25.00")),
                        new LineItem("lamp", 1, Money.of("70.00")))
                .withCoupon("WELCOME5");
        System.out.println(defaultEngine().price(order).render());
    }
}
