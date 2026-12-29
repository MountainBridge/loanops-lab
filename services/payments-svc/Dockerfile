FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src ./src
RUN mvn -q -B package -DskipTests

FROM eclipse-temurin:17-jre
WORKDIR /srv
COPY --from=build /src/target/payments-svc-0.1.0.jar app.jar
COPY --from=build /src/target/lib ./lib
EXPOSE 8081
RUN useradd -r app
USER app
CMD ["java", "-cp", "app.jar:lib/*", "lab.loanops.payments.PaymentsServer"]
