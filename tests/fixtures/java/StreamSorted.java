import java.util.List;
import java.util.stream.Collectors;

public class StreamSorted {
    public static List<Integer> descending(List<? extends Integer> values) {
        return values.stream().sorted((a, b) -> b - a).collect(Collectors.toList());
    }

    public static List<String> byText(List<String> words) {
        return words.stream().sorted(String::compareTo).collect(Collectors.toList());
    }
}
