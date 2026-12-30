import java.util.Arrays;
import java.util.List;
import java.util.stream.Collectors;

public class Main {
    static List<Integer> descending(List<? extends Integer> xs) {
        return xs.stream().sorted((a, b) -> b - a).collect(Collectors.toList());
    }

    static List<Integer> byRemainder(List<Integer> xs) {
        return xs.stream().sorted((a, b) -> (a % 2) - (b % 2)).collect(Collectors.toList());
    }

    static List<Integer> negated(List<Integer> xs) {
        return xs.stream().sorted((a, b) -> -Integer.compare(a, b)).collect(Collectors.toList());
    }

    static List<Integer> bySign(List<Integer> xs) {
        return xs.stream().sorted((a, b) ->
                Integer.compare(a < 0 ? -1 : 1, b < 0 ? -1 : 1)).collect(Collectors.toList());
    }

    static List<String> byPosition(List<String> words) {
        return words.stream()
                .sorted((a, b) -> Integer.compare(a.indexOf("x"), b.indexOf("x")))
                .collect(Collectors.toList());
    }

    static String inJavaOrder(List<String> words) {
        return words.stream().sorted(String::compareTo).collect(Collectors.joining("|"));
    }

    static List<List<Integer>> nested(List<Integer> xs, List<Integer> ys) {
        return xs.stream().map(x -> ys.stream()
                .sorted((a, b) -> x + 1 > 0 ? a - b : b - a)
                .collect(Collectors.toList()))
                .collect(Collectors.toList());
    }

    public static void main(String[] args) {
        System.out.println(nested(Arrays.asList(-1, 1, 2147483647), Arrays.asList(1, 2)));
        System.out.println(descending(Arrays.asList(1, 2, 3)));
        System.out.println(bySign(Arrays.asList(1, -1)));
        System.out.println(negated(Arrays.asList(2, 1)));
        System.out.println(descending(Arrays.asList(-2147483648, 1)));
        System.out.println(byRemainder(Arrays.asList(3, 2, 4, -1, 1)));
        List<String> positions = byPosition(Arrays.asList("\uD83D\uDE00x", "ax"));
        System.out.println(positions.get(0).equals("ax") ? "offset" : "wrong offset");
        String joined = inJavaOrder(Arrays.asList("\uE000", "aa", "\uD83D\uDE00", "a"));
        System.out.println(joined.equals("a|aa|\uD83D\uDE00|\uE000") ? "UTF-16" : "wrong order");
    }
}
