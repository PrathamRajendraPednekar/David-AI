"""Retrieval evaluation on SYNTHETIC documents with hand-labelled questions.

    python tests/retrieval_eval.py     compares TF-IDF, embeddings and both together

The texts are short and clean, so the results show that the pipeline works. They do
not predict performance on real documents.
"""
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.Documents import Retrieval, Store
from tests import make_docs

HANDBOOK = [
    "Annual leave. Full-time employees receive 24 days of paid annual leave per calendar year.\nUnused days, up to a maximum of 5, carry over until the end of March.",
    "Sick leave. Employees must inform their manager before 9 am on the first day of illness.\nA doctor's certificate is needed from the third consecutive day.",
    "Remote work. Staff may work from home two days per week after finishing probation.\nWednesday is an office day for every team.",
    "Expenses. Travel costs are reimbursed within 14 days once receipts are submitted.\nMeals are covered up to 30 euros per day.",
    "Probation. New hires complete a probation period of three months.\nEither side may end the contract with two weeks of notice during this time.",
    "Parental leave. Parents may take 16 weeks of paid leave after a birth or adoption.\nThe leave can be divided into two blocks.",
    "Training. Every employee has a yearly learning budget of 1200 euros.\nCourses need approval from the team lead.",
    "Equipment. Laptops are replaced every four years.\nDamage or loss must be reported to the IT desk within 24 hours.",
]
BIOLOGY = [
    ("Photosynthesis", "Chloroplasts capture sunlight and turn carbon dioxide and water into glucose and oxygen.", ""),
    ("Cellular respiration", "Mitochondria break down glucose with oxygen to release energy as ATP.", ""),
    ("Osmosis", "Water moves through a semipermeable membrane towards the higher solute concentration.", ""),
    ("DNA replication", "Helicase unwinds the double helix and DNA polymerase builds the new strands.", ""),
    ("Mitosis", "One parent cell divides into two genetically identical daughter cells.", ""),
    ("Meiosis", "Four gametes form, each with half the number of chromosomes.", "Crossing over increases variety."),
    ("Enzymes", "Enzymes are catalysts that lower activation energy. High temperatures denature them.", ""),
    ("Natural selection", "Organisms with useful traits survive and reproduce more often.", ""),
]
ROUTER = [
    ("First setup", "Connect the power cable and wait until the front light turns solid green."),
    ("Wireless name and password", "Open 192.168.1.1 in a browser to change the network name and passphrase."),
    ("Factory reset", "Hold the small button on the back for ten seconds to restore the original settings."),
    ("Firmware", "Updates install automatically at night. The device restarts once."),
    ("Guest network", "Visitors can use a separate network that cannot reach your own devices."),
    ("Parental controls", "Set daily time limits or block categories of websites for chosen devices."),
    ("Troubleshooting", "A blinking red light means there is no signal from the provider. Check the outside line."),
    ("Warranty", "The product is covered for two years from purchase. Water damage is excluded."),
]
RECIPES = ("Tomato soup. Simmer the tomatoes with onions and basil for 25 minutes, then blend.\n\n"
           "Flatbread. Mix flour, yoghurt and salt, rest the dough for half an hour and fry it in a dry pan.\n\n"
           "Lentil curry. Cook red lentils in coconut milk with turmeric until soft.\n\n"
           "Chocolate cake. Bake at 180 degrees for 35 minutes and let it cool before slicing.")

# (question, file, location)
QUESTIONS = [
    ("How many days of annual leave do employees get?", "handbook.pdf", "page 1"),
    ("How much holiday can I move into next year?", "handbook.pdf", "page 1"),
    ("When is a doctor's certificate required?", "handbook.pdf", "page 2"),
    ("What should I do if I wake up feeling unwell?", "handbook.pdf", "page 2"),
    ("Can I do my job from my house?", "handbook.pdf", "page 3"),
    ("How quickly are travel costs reimbursed?", "handbook.pdf", "page 4"),
    ("What is the limit for food on business trips?", "handbook.pdf", "page 4"),
    ("How long is the probation period?", "handbook.pdf", "page 5"),
    ("How much time off do new mothers and fathers have?", "handbook.pdf", "page 6"),
    ("What is the yearly learning budget?", "handbook.pdf", "page 7"),
    ("My computer was stolen, who do I tell?", "handbook.pdf", "page 8"),
    ("What do chloroplasts produce?", "biology.pptx", "slide 1"),
    ("How do cells obtain energy from sugar?", "biology.pptx", "slide 2"),
    ("In which direction does water move during osmosis?", "biology.pptx", "slide 3"),
    ("Which enzyme unwinds the double helix?", "biology.pptx", "slide 4"),
    ("How is genetic material copied?", "biology.pptx", "slide 4"),
    ("How many cells result from mitosis?", "biology.pptx", "slide 5"),
    ("How are sperm and egg cells made?", "biology.pptx", "slide 6"),
    ("What happens to enzymes at high temperatures?", "biology.pptx", "slide 7"),
    ("Why do some species adapt over generations?", "biology.pptx", "slide 8"),
    ("How do I change the wireless password?", "router.docx", 'section "Wireless name and password"'),
    ("How can I return the device to its default state?", "router.docx", 'section "Factory reset"'),
    ("When are firmware updates installed?", "router.docx", 'section "Firmware"'),
    ("How do I give friends internet access safely?", "router.docx", 'section "Guest network"'),
    ("Can I restrict how long my children are online?", "router.docx", 'section "Parental controls"'),
    ("What does a blinking red light mean?", "router.docx", 'section "Troubleshooting"'),
    ("Is water damage covered by the warranty?", "router.docx", 'section "Warranty"'),
]
UNANSWERABLE = [
    "What is the population of Brazil?", "Who won the football world cup?",
    "How do I file a patent?", "What is the boiling point of mercury?",
    "Who painted the Mona Lisa?", "What are the company's quarterly profits?",
    "How do black holes form?", "Which train goes to Vienna?",
]


def build(folder: Path):
    """Create and index the documents. Returns their passages."""
    files = [make_docs.pdf(folder / "handbook.pdf", HANDBOOK),
             make_docs.pptx(folder / "biology.pptx", BIOLOGY),
             make_docs.docx(folder / "router.docx", ROUTER), folder / "recipes.txt"]
    files[3].write_text(RECIPES, encoding="utf-8")
    return Store.passages([Store.add(f).id for f in files])


def evaluate(passages, mode: str) -> dict:
    result = {k: 0 for k in (1, 3, 5)}
    gated = 0
    for question, name, location in QUESTIONS:
        ranked = Retrieval.rank(question, passages, mode=mode, gate=False)
        for k in result:
            result[k] += any((p.name, p.location) == (name, location) for p in ranked[:k])
        accepted = Retrieval.rank(question, passages, mode=mode)[:5]
        gated += any((p.name, p.location) == (name, location) for p in accepted)
    rejected = sum(not Retrieval.rank(q, passages, mode=mode) for q in UNANSWERABLE)
    total = len(QUESTIONS)
    return {**{f"recall@{k}": hits / total for k, hits in result.items()},
            "recall@5 with evidence check": gated / total,
            "unanswerable rejected": rejected / len(UNANSWERABLE)}


def main() -> None:
    from Backend.Config import Settings, configure
    models = Path(sys.argv[1]) if len(sys.argv) > 1 else Settings().base_data_dir / "models"
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        configure(Settings(base_data_dir=folder))
        from Backend.Documents import Embeddings
        from fastembed import TextEmbedding
        Embeddings._model = TextEmbedding(Embeddings.model_name(), cache_dir=str(models))
        Embeddings._loaded_name = Embeddings.model_name()
        passages = build(folder)
        print(f"SYNTHETIC data: {len(passages)} passages, {len(QUESTIONS)} questions, "
              f"{len(UNANSWERABLE)} unanswerable")
        for mode in ("tfidf", "embedding", "hybrid"):
            print(mode.ljust(10), "  ".join(f"{k} {v:.0%}" for k, v in evaluate(passages, mode).items()))
        if "-v" in sys.argv:
            import numpy as np
            vectors = Store.vectors(passages)
            for q in [q for q, *_ in QUESTIONS] + UNANSWERABLE:
                cos = float(np.max(vectors @ Embeddings.embed([q])[0]))
                cov = max(c for _, c in Retrieval.tfidf_scores(q, [p.text for p in passages]))
                print(f"{cos:.2f} {cov:.2f} {q}")


if __name__ == "__main__":
    main()
