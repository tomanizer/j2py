import java.util.Objects;

public final class ValueSemantics {
    public static int hashOf(String s) {
        return Objects.hashCode(s);
    }

    public static int increment(String s) {
        return s.hashCode() + 1;
    }

    public static boolean sameType(String a, String b) {
        if (a == null || b == null) return false;
        return a.getClass() == b.getClass();
    }

    public boolean accepts(Object other) {
        if (other == null) return false;
        return getClass() == other.getClass();
    }
}
