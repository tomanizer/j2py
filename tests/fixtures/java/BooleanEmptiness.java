import java.util.List;
import java.util.Map;
import java.util.Set;

public final class BooleanEmptiness {
    public static boolean snapshot(String text) {
        return text != null && !text.isEmpty();
    }

    public static boolean assigned(List<String> items) {
        boolean present = !items.isEmpty();
        return present;
    }

    public static boolean hasTags(Set<String> tags) {
        return !tags.isEmpty();
    }

    public static boolean hasKeys(Map<String, Integer> counts) {
        return counts != null && !counts.isEmpty();
    }
}
