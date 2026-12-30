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

    static int objectDifference(Object left, Object right) {
        return left.toString().compareTo(right.toString());
    }

    static int erased(Comparable left, Object right) {
        return left.compareTo(right);
    }

    public static void main(String[] args) {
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
