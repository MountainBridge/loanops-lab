package loanops;

import com.intuit.karate.junit5.Karate;

/**
 * Runs every feature under src/test/resources/features.
 * Filter by tag:  mvn test -Dkarate.options="--tags @business"
 * Point at another env:  mvn test -Dorigination.url=http://host:8000
 */
class ApiTest {

    @Karate.Test
    Karate all() {
        return Karate.run("classpath:features").relativeTo(getClass());
    }
}
