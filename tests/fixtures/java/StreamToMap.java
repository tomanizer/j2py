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

    Integer keep(Integer row) {
        return row;
    }

    static Map<Integer, Integer> references(List<Integer> rows, StreamToMap f) {
        return rows.stream().collect(Collectors.toMap(f::keep, Integer::valueOf));
    }

    public static Map<Long, Long> magnitudes(List<Long> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, Math::abs));
    }

    public static Map<Integer, Integer> absolute(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> Math.abs(v)));
    }

    public static Map<Integer, Boolean> overflowed(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> Math.abs(v) < 0));
    }

    public static Map<Integer, String> characterArrays(List<char[]> rows) {
        return rows.stream().collect(Collectors.toMap(k -> 1, String::valueOf));
    }

    static List<Integer> increment(List<Integer> rows) {
        return rows.stream().map((Integer n) -> n + 1).collect(Collectors.toList());
    }

    static List<Integer> mappedRound(List<Long> rows) {
        return rows.stream().map(v -> Math.round(v)).collect(Collectors.toList());
    }

    static Map<Long, Integer> nearest(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Integer>toMap(k -> k, Math::round));
    }

    static Map<Long, Double> floors(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Double>toMap(k -> k, Math::floor));
    }

    static Map<Long, Boolean> sameFloor(List<Long> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k,
                v -> Math.floor(v) == 9007199254740993L));
    }

    static boolean roundedFloat(float n) { return n == 4611686568183201792d; }
    static boolean roundedDouble(double n) { return n == 9007199254740992d; }

    static Map<Boolean, Boolean> precision(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Boolean, Boolean>toMap(
                StreamToMap::roundedFloat, v -> StreamToMap.roundedDouble(v)));
    }

    static boolean sameFloat(float n) { return n == 16777217; }
    static boolean sameDouble(double n) { return 9007199254740993L == n; }

    static boolean minusOne(float n) { return n == 0xffffffff; }

    static Map<Long, Boolean> signed(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Long, Boolean>toMap(k -> k, StreamToMap::minusOne));
    }

    static Map<Boolean, Boolean> promoted(List<Long> rows) {
        return rows.stream().collect(Collectors.<Long, Boolean, Boolean>toMap(
                StreamToMap::sameFloat, v -> StreamToMap.sameDouble(v)));
    }

    static int pick(int n) { return n; }

    static Map<Integer, Integer> observed(List<Integer> rows) {
        return rows.stream().collect(Collectors.toMap(k -> k, v -> new StreamToMap().pick(v)));
    }

    public static List<Map<Integer, Integer>> nested(List<Integer> xs, List<Integer> ys) {
        return xs.stream().map(x -> ys.stream()
                .filter(y -> y > x)
                .collect(Collectors.toMap(k -> k, v -> x)))
                .collect(Collectors.toList());
    }
}
