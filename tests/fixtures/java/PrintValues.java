public final class PrintValues {
    public static void write(boolean ready, Boolean previous, String label) {
        System.out.print(label);
        System.out.print(": ");
        boolean _j2pyPrint = ready && previous != null;
        System.out.println(_j2pyPrint);
        System.out.print(previous);
        for (int System = 2; System > 0; System--) {
            java.lang.System.out.print(System);
        }
        System.out.println();
    }
}
