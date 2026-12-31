public class Main {
    static Boolean negate(Boolean value) {
        return value == null ? null : !value.booleanValue();
    }

    static boolean isTrue(Object value) {
        return Boolean.TRUE.equals(value);
    }

    static int number(boolean value) {
        return value ? 1 : 0;
    }

    static int sum(Integer first, Long second) {
        return first.intValue() + (int) second.longValue();
    }

    public static void main(String[] args) {
        System.out.println(negate(null) == null ? "null" : "value");
        System.out.println(negate(true).toString());
        System.out.println(negate(false).toString());
        System.out.println(number(isTrue(true)));
        System.out.println(number(isTrue(1)));
        System.out.println(number(isTrue(null)));
        System.out.println(number(negate(false) == Boolean.TRUE));
        System.out.println(Boolean.FALSE.toString());
        System.out.println(sum(2, 3L));
        try {
            Boolean missing = null;
            System.out.println(number(missing.booleanValue()));
        } catch (NullPointerException e) {
            System.out.println("null value");
        }
    }
}
