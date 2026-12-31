import java.util.HashMap;
import java.util.Hashtable;
import java.util.Map;

public class MapUpdate {
    private final Map<String, Integer> counts = new HashMap<>();

    public Map<String, Integer> load() {
        return counts;
    }

    public String update() {
        Map<String, String> names = new HashMap<>();
        names.put("key", "alpha");
        return names.get("key");
    }

    public String replace(Map<String, String> names, String key, String value) {
        String previous = names.put(key, value);
        return previous;
    }

    public Integer count(String key, int value) {
        return load().put(key, value);
    }

    public int previousLength(Map<String, String> names) {
        return names.put("key", "beta").length();
    }

    public int index(Map<Integer, Integer> squares, int i) {
        squares.put(i++, i * i);
        return i;
    }

    public String strict(Hashtable<String, String> table, String key, String value) {
        return table.put(key, value);
    }
}
