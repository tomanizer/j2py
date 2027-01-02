public class Main {
    static class Sink {
        void print(boolean value) {}
    }

    static class Wrapper {
        Sink out = new Sink();
    }

    static void customStream(Wrapper System) {
        System.out.print(false);
        java.lang.System.out.println(true);
    }

    public static void main(String[] args) {
        boolean ready = true;
        Boolean missing = null;
        String label = null;
        Object boxed = false;
        System.out.print(ready);
        System.out.print(":");
        System.out.println(!ready);
        System.out.print(args.length == 0);
        System.out.println();
        System.out.println(boxed);
        System.out.print(missing);
        System.out.print(label);
        System.out.println((Object) null);
        boolean _j2py_print = false;
        (System.out).println(_j2py_print);
        customStream(new Wrapper());
        while (ready) {
            Wrapper System = new Wrapper();
            System.out.print(false);
            break;
        }
        System.out.println("done");
    }
}
