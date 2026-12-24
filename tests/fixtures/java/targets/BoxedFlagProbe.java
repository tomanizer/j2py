public final class BoxedFlagProbe {
    public static Boolean negate(Boolean value) {
        if (value == null) return null;
        return !value.booleanValue();
    }

    public static Boolean[] flags() {
        return new Boolean[] {Boolean.FALSE, Boolean.TRUE};
    }
}
