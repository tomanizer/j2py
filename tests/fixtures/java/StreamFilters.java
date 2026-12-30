import java.util.List;
import java.util.stream.Collectors;

public class StreamFilters {
    public static List<Integer> select(List<Integer> xs) {
        return xs.stream().filter(x -> x == 1 || x == 2)
                .filter(x -> x > 1).collect(Collectors.toList());
    }

    public static List<Integer> overflow(List<Integer> xs) {
        return xs.stream().filter(x -> x + 1 < 0)
                .filter(y -> y > 0).collect(Collectors.toList());
    }

    public static List<Integer> range(List<Integer> xs, boolean strict) {
        return xs.stream().filter(x -> strict ? x > 2 : x > 0)
                .filter(x -> x < 4).collect(Collectors.toList());
    }
}
