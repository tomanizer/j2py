import java.util.Objects;

/** Reduced expressions from Jackson Version. Each entry point has a supported signature. */
public final class VersionQualifierProbe {
    public static boolean isSnapshot(String s) {
        return s != null && !s.isEmpty();
    }

    public static int compare(String a, String b) {
        if (a == null || b == null) return 0;
        return a.compareTo(b);
    }

    public static int hashOf(String s) {
        return Objects.hashCode(s);
    }

    public static boolean sameType(String a, String b) {
        if (a == null || b == null) return false;
        return a.getClass() == b.getClass();
    }
}
