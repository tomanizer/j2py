import java.util.List;
import java.util.stream.Collectors;

public class ChainedStreamMaps {
    public static List<Integer> addThenDouble(List<Integer> rows) {
        return rows.stream()
                .map(row -> row + 1)
                .map(total -> total * 2)
                .collect(Collectors.toList());
    }

    public static List<Integer> filterBetweenMaps(List<Integer> rows) {
        return rows.stream()
                .filter(row -> row > 0)
                .map(row -> row + 1)
                .filter(total -> total * 2 > 4)
                .map(big -> big * big)
                .collect(Collectors.toList());
    }
}
