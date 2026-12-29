package lab.loanops.payments;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * Links a JUnit test to a story in docs/stories.md, e.g. {@code @Story(value = "LOAN-201", kind = "business")}.
 * tools/coverage_by_story.py reads these annotations; RUNTIME retention lets a JUnit listener read them too.
 */
@Retention(RetentionPolicy.RUNTIME)
@Target({ElementType.METHOD, ElementType.TYPE})
public @interface Story {
    String value();

    /** "business" or "technical". */
    String kind();
}
