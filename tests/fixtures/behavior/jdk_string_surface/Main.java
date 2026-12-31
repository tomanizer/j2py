import java.util.*;

public class Main {
    String normalize(String raw) {
        return raw.trim().toLowerCase().replace(" ", "-");
    }

    String classify(String raw) {
        String normalized = normalize(raw);
        if (normalized.isEmpty()) {
            return "blank";
        }
        if (normalized.startsWith("alpha") && normalized.contains("beta")) {
            return normalized.toUpperCase();
        }
        return normalized;
    }

    int segmentCount(String raw) {
        String[] parts = raw.trim().split(",");
        return parts.length;
    }

    int normalizedLength(String raw) {
        return normalize(raw).length();
    }

    static int difference(String left, String right) {
        return left.compareTo(right);
    }

    static int formatted(String value, String other) {
        return String.format("%s", value).compareTo(other);
    }

    static int formattedArray(String[] values, String other) {
        return String.format("%s", values).compareTo(other);
    }

    static int joinedValues(String other, String... values) {
        return String.join(".", values).compareTo(other);
    }

    static int joined(String[] values, String other) {
        return String.join(",", values).compareTo(other);
    }

    static int joinedLookup(Map<String, String> m, String other) {
        return String.join(",", m.get("k")).compareTo(other);
    }

    static int fromMap(Map<String, String> values, String other) {
        return values.get("key").compareTo(other);
    }

    static int hexDifference(long n, String other) {
        return Long.toHexString(n).compareTo(other);
    }

    static int characters(Character left, java.lang.Character right) {
        return left.compareTo(right);
    }

    static int boxed(char left, Character right) {
        return Character.valueOf(left).compareTo(right);
    }

    static int objectDifference(Object left, Object right) {
        return left.toString().compareTo(right.toString());
    }

    static int erased(Comparable left, Object right) {
        return left.compareTo(right);
    }

    public static void main(String[] args) {
        System.out.println(formatted("\uD83D\uDE00", "\uE000"));
        System.out.println(joined(new String[] {"alpha", "zeta"}, "alpha,alpha"));
        System.out.println(formatted(null, "null"));
        System.out.println(formattedArray(new String[]{"alpha", "1"}, "alpha"));
        System.out.println(formattedArray(new String[]{null, "1"}, "null"));
        System.out.println(formattedArray(null, "null"));
        System.out.println(joinedValues("alpha.1", "alpha", "1"));
        System.out.println(joinedValues("null", (String) null));
        System.out.println(joined(new String[] {"a", null, "b"}, "a,null,b"));
        try {
            joined(null, "other");
        } catch (NullPointerException expected) {
            System.out.println("null elements array");
        }
        Map<String, String> names = new HashMap<>();
        System.out.println(joinedLookup(names, "null"));
        try {
            fromMap(names, "\uE000");
        } catch (NullPointerException expected) {
            System.out.println("missing string value");
        }
        System.out.println(Integer.toString(10).compareTo("2"));
        System.out.println(Long.toString(-20L).compareTo("-1"));
        System.out.println(Integer.toBinaryString(-1).compareTo("1"));
        System.out.println(hexDifference(-1L, "f"));
        System.out.println(Character.toString(128512).compareTo("\uE000"));
        System.out.println(characters('a', 'z'));
        System.out.println(boxed("\uD803".charAt(0), "\uD800".charAt(0)));
        try {
            characters(null, 'x');
        } catch (NullPointerException expected) {
            System.out.println("null character receiver");
        }
        System.out.println(erased("alpha", "zeta"));
        System.out.println(erased("\uD83D\uDE00", "\uE000"));
        System.out.println(erased(2, 10));
        System.out.println(difference("", "//0.0.0"));
        System.out.println(difference("alpha", "zeta"));
        System.out.println(difference("\uD83D\uDE00", "\uE000"));
        System.out.println(difference("prefix", "prefix\uD83D\uDE00"));
        System.out.println(difference("\uD800", "\uD803"));
        try {
            difference("missing", null);
        } catch (NullPointerException expected) {
            System.out.println("null argument");
        }
        System.out.println(objectDifference(true, "true"));
        System.out.println(objectDifference("\uD83D\uDE00", "\uE000"));
        try {
            objectDifference(null, "right");
        } catch (NullPointerException expected) {
            System.out.println("null object receiver");
        }
        Main demo = new Main();
        System.out.println(demo.classify("  Alpha Beta  "));
        System.out.println(demo.classify("   "));
        System.out.println(demo.segmentCount("red,green,blue"));
        System.out.println(demo.normalizedLength("  Two Words  "));
    }
}
