public class Main {
    static class Root {
        int deep(int v) {
            return v + 100;
        }
    }

    static class Base extends Root {
        int kind() {
            return 1;
        }

        static int fixed() {
            return 7;
        }

        int viaBase() {
            return kind();
        }
    }

    static class Sub extends Base {
        int first = kind() + 1;
        int second;

        Sub() {
            second = deep(first);
        }

        int plain() {
            return kind() + fixed();
        }

        int superKind() {
            return super.kind();
        }
    }

    static class Overriding extends Sub {
        @Override
        int kind() {
            return 5;
        }

        int all() {
            return viaBase() * 10 + superKind();
        }
    }

    static int label() {
        return 90;
    }

    static class Tag {
        public int label() {
            return 1;
        }

        public static int size() {
            return 2;
        }
    }

    static class RedTag extends Tag {
        int both() {
            return label() * 10 + size();
        }
    }

    enum Op {
        ADD {
            int apply(int v) {
                return start() + v;
            }
        };

        int start() {
            return 60;
        }

        abstract int apply(int v);
    }

    public static void main(String[] args) {
        Sub sub = new Sub();
        System.out.println(sub.first + " " + sub.second + " " + sub.plain());
        Overriding other = new Overriding();
        System.out.println(other.first + " " + other.second + " " + other.plain());
        System.out.println(other.all());
        Base anonymous = new Base() {
            int extra() {
                return 20;
            }

            @Override
            int viaBase() {
                return kind() + extra() + deep(1);
            }
        };
        System.out.println(anonymous.viaBase());
        System.out.println(new RedTag().both() + " " + Op.ADD.apply(3));
    }
}
