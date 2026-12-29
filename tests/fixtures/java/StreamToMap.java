import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class StreamToMap {
    public static Map<Integer, Integer> index(List<? extends Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k + 1, v -> v * 10));
    }
}
