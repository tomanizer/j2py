public class StaticInitialization {
    static final StaticInitialization ROOT = new StaticInitialization();
    static Deep shared = new Deep(1);
    static int total = Limits.MAX + 1;
    static int twice = total * 2;

    static class Deep {
        static final Deep FIRST = new Deep(0);
        int size = 5;

        Deep(int step) {
            if (step > 0) {
                size = FIRST.size + step;
            }
        }

        static class Deeper {
            static final Deeper ONLY = new Deeper();
            static final Deep ABOVE = FIRST;
        }
    }

    static class Limits {
        static final int MAX = 10;
    }

    static Deep copy() {
        return new Deep(shared.size);
    }
}
