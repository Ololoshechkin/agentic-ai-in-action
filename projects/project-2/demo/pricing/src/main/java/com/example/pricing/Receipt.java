package com.example.pricing;

import java.util.List;

/** The priced order: the subtotal, one line per rule that changed the total, and the total. */
public record Receipt(Money subtotal, List<Line> lines, Money total) {

    /** A rule's effect: by how much it changed the total and what the running total was afterwards. */
    public record Line(String rule, Money delta, Money runningTotal) {
    }

    public String render() {
        StringBuilder out = new StringBuilder();
        out.append(String.format("%-16s %9s%n", "subtotal", subtotal));
        for (Line line : lines) {
            out.append(String.format("%-16s %9s  -> %s%n", line.rule(), line.delta(), line.runningTotal()));
        }
        out.append(String.format("%-16s %9s", "total", total));
        return out.toString();
    }
}
