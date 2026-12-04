/** 7. instanceof 사슬. 마지막 else가 "나머지 모두"를 받는다. */
public class Site7InstanceofChain {
    static int limit(Kind k) {
        if (k instanceof Regular) {
            return 3;
        } else {
            return 5;
        }
    }
}
