import java.util.*;

public final class StringCompare {
    private String label;

    public int compareLabel(StringCompare other) {
        return label.compareTo(other.label);
    }

    public static int compare(String left, java.lang.String right) {
        return left.compareTo(right);
    }

    public static int suffix(java.lang.String left, String right) {
        return left.substring(1).compareTo(right);
    }

    public static int formatted(String value, String other) {
        return String.format("%s", value).compareTo(other);
    }

    public static int formattedArray(String[] values, String other) {
        return String.format("%s", values).compareTo(other);
    }

    public static int joined(String[] values, String other) {
        return String.join(",", values).compareTo(other);
    }

    public static int joinedLookup(Map<String, String> m, String other) {
        return String.join(",", m.get("k")).compareTo(other);
    }

    public static int fromMap(Map<String, String> values, String other) {
        return values.get("key").compareTo(other);
    }

    public static int hexDifference(long n, String other) {
        return Long.toHexString(n).compareTo(other);
    }

    public static int characters(Character left, java.lang.Character right) {
        return left.compareTo(right);
    }

    public static int boxed(char left, Character right) {
        return Character.valueOf(left).compareTo(right);
    }

    public static int objects(Object left, Object right) {
        return left.toString().compareTo(right.toString());
    }
}
