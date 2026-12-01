from locust import HttpUser, task, between


COMPETITION_ID = "6b0f1c6a09df79cbd7758e93"
PARTICIPANT_ID = "6b0f1c6a09df79cbd7758e98"


class ArenaCodeUser(HttpUser):
    wait_time = between(1, 2)

    @task(3)
    def consultar_competicoes(self):
        self.client.get(
            "/competitions",
            name="/competitions"
        )

    @task(3)
    def consultar_participantes(self):
        self.client.get(
            f"/competitions/{COMPETITION_ID}/participants",
            name="/competitions/{id}/participants"
        )

    @task(2)
    def consultar_submissoes_recentes(self):
        self.client.get(
            f"/competitions/{COMPETITION_ID}/submissions/recent",
            name="/competitions/{id}/submissions/recent"
        )

    @task(2)
    def consultar_historico(self):
        self.client.get(
            f"/competitions/{COMPETITION_ID}/participants/"
            f"{PARTICIPANT_ID}/submissions",
            name="/competitions/{id}/participants/{id}/submissions"
        )

    @task(1)
    def verificar_saude(self):
        self.client.get("/health")