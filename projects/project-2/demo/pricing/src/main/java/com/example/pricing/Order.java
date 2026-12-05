package com.example.pricing;

import java.util.List;
import java.util.Optional;

/** What the customer is buying, plus the coupon code they typed, if any. */
public record Order(Customer customer, List<LineItem> items, Optional<String> couponCode) {

    public static Order of(Customer customer, LineItem... items) {
        return new Order(customer, List.of(items), Optional.empty());
    }

    public Order withCoupon(String code) {
        return new Order(customer, items, Optional.ofNullable(code));
    }

    /** Sum of the line totals, before any rule is applied. */
    public Money subtotal() {
        Money sum = Money.ZERO;
        for (LineItem item : items) {
            sum = sum.plus(item.total());
        }
        return sum;
    }
}
