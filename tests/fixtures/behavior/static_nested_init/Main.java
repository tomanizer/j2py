public class Main {
    static final Main ROOT = new Main();
    static Deep shared = new Deep(1);
    static int total = Limits.MAX + 1;
    static int twice = total * 2;
    static Kind kind = Kind.SECOND;

    enum Kind { FIRST, SECOND }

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

            Deep above() {
                return new Deep(2);
            }
        }
    }

    static class Limits {
        static final int MAX = 10;
    }

    public static void main(String[] args) {
        System.out.println(ROOT != null ? 1 : 0);
        System.out.println(shared.size);
        System.out.println(Deep.FIRST.size);
        System.out.println(total);
        System.out.println(twice);
        System.out.println(kind == Kind.SECOND ? 1 : 0);
        System.out.println(Deep.Deeper.ABOVE == Deep.FIRST ? 1 : 0);
        System.out.println(Deep.Deeper.ONLY.above().size);
    }
}
