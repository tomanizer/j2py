public class LazyReads {
    static int[] load(int[] values) {
        if (values == null) { throw new IllegalArgumentException("unexpected read"); }
        return values;
    }
    public static boolean both(boolean enabled, int[] values) {
        int i = 0;
        return enabled && load(values)[++i] > 0;
    }
    public static boolean either(boolean enabled, int[] values) {
        int i = 0;
        return enabled || load(values)[i++] > 0;
    }
    public static int choose(boolean enabled, int[] yes, int[] no) {
        int i = 0;
        int result = enabled ? load(yes)[++i] : load(no)[i++];
        return result + i;
    }
    public static boolean nested(boolean first, boolean second, int[] values) {
        int i = 0;
        return first && (second || load(values)[++i] > 0);
    }
    public static int alternative(boolean first, boolean second, int[] values) {
        int i = 0;
        if (first) { return 7; }
        else if (second && load(values)[++i] > 0) { return i; }
        return i;
    }
    public static int count(int[] values) {
        int i = 0;
        int count = 0;
        while (i < values.length && values[i++] > 0) {
            count++;
            if (count > values.length) { return -1; }
        }
        return count;
    }
}
