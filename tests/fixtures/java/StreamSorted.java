import java.util.List;
import java.util.stream.Collectors;

public class StreamSorted {
    public static List<Integer> descending(List<? extends Integer> values) {
        return values.stream().sorted((a, b) -> b - a).collect(Collectors.toList());
    }

    public static List<Integer> negated(List<Integer> xs) {
        return xs.stream().sorted((a, b) -> -Integer.compare(a, b)).collect(Collectors.toList());
    }

    public static List<Integer> bySign(List<Integer> xs) {
        return xs.stream().sorted((a, b) ->
                Integer.compare(a < 0 ? -1 : 1, b < 0 ? -1 : 1)).collect(Collectors.toList());
    }

    public static List<String> byPosition(List<String> words) {
        return words.stream()
                .sorted((a, b) -> Integer.compare(a.indexOf("x"), b.indexOf("x")))
                .collect(Collectors.toList());
    }

    public static List<String> byText(List<String> words) {
        return words.stream().sorted(String::compareTo).collect(Collectors.toList());
    }

    public static List<List<Integer>> nested(List<Integer> xs, List<Integer> ys) {
        return xs.stream().map(x -> ys.stream()
                .sorted((a, b) -> x > 0 ? a - b : b - a)
                .collect(Collectors.toList()))
                .collect(Collectors.toList());
    }
}
