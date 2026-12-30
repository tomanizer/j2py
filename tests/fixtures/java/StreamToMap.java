import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public class StreamToMap {
    public static Map<Integer, Integer> index(List<? extends Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k + 1, v -> v * 10));
    }

    public static Map<Integer, Integer> codes(List<Character> rows) {
        return rows.stream().collect(Collectors.toMap(Math::abs, Math::incrementExact));
    }

    public static Map<Long, Long> magnitudes(List<Long> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, Math::abs));
    }

    public static List<Map<Integer, Integer>> nested(List<Integer> xs, List<Integer> ys) {
        return xs.stream().map(x -> ys.stream()
                .filter(y -> y > x)
                .collect(Collectors.toMap(k -> k, v -> x)))
                .collect(Collectors.toList());
    }
}
