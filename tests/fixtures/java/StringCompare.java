public final class StringCompare {
    public static int compare(String left, java.lang.String right) {
        return left.compareTo(right);
    }

    public static int suffix(java.lang.String left, String right) {
        return left.substring(1).compareTo(right);
    }

    public static int objects(Object left, Object right) {
        return left.toString().compareTo(right.toString());
    }
}
