package com.example.pricing;

/**
 * One step of the pricing pipeline. Rules run one after another, each one sees the running total
 * left by the rules before it and returns the new running total (or the same value to skip).
 */
public interface PricingRule {

    /** Unique rule name, shown on the receipt. */
    String name();

    Money apply(Order order, Money runningTotal);
}
