package com.example.pricing;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import org.junit.jupiter.api.Test;

class PricingEngineTest {

    private static final Customer BOB = new Customer(2, "Bob", Tier.STANDARD);
    private static final Customer ALICE = new Customer(1, "Alice", Tier.GOLD);
    private static final List<LineItem> CART = List.of(
            new LineItem("book", 2, Money.of("25.00")),
            new LineItem("lamp", 1, Money.of("70.00")));

    private final PricingEngine engine = Shop.defaultEngine();

    @Test
    void standardCustomerPaysVatOnTheSubtotal() {
        Receipt receipt = engine.price(new Order(BOB, CART, java.util.Optional.empty()));

        assertEquals(Money.of("120.00"), receipt.subtotal());
        assertEquals(Money.of("144.00"), receipt.total()); // 120.00 + 20 % VAT
    }

    @Test
    void goldCustomerGetsTenPercentOffBeforeVat() {
        Receipt receipt = engine.price(new Order(ALICE, CART, java.util.Optional.empty()));

        assertEquals(Money.of("129.60"), receipt.total()); // (120.00 - 10 %) + 20 % VAT
    }

    @Test
    void couponIsTakenOffBeforeVat() {
        Receipt receipt = engine.price(new Order(BOB, CART, java.util.Optional.of("WELCOME5")));

        assertEquals(Money.of("138.00"), receipt.total()); // (120.00 - 5.00) + 20 % VAT
    }

    @Test
    void goldCustomerWithCouponIsDiscountedBeforeVat() {
        Receipt receipt = engine.price(new Order(ALICE, CART, java.util.Optional.of("WELCOME5")));

        assertEquals(Money.of("123.60"), receipt.total()); // ((120.00 - 10 %) - 5.00) + 20 % VAT
    }
}
