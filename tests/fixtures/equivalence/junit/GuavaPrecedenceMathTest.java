package com.google.common.math;

import static org.junit.Assert.assertEquals;
import org.junit.Test;

public class GuavaPrecedenceMathTest {
    @Test public void testExpandedCapacity() {
        assertEquals(22, GuavaPrecedenceMath.expandedCapacity(10));
    }
}
