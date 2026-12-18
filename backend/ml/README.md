# Training the ReliefSync models

    pip install scikit-learn pandas joblib numpy        # from the backend folder
    python ml/train_model.py --csv data/flood.csv --target <TARGET COLUMN> --name risk \
        --drop <id/name columns> --source "<where you got it>" --licence "<its licence>"

* `--name risk`   -> disaster-risk model, shown on Analytics -> "AI risk model" and used to
                     score an area and save the result to the map.
* `--name demand` -> resource-demand model (needs real demand/consumption records).
* 2-class target -> classification (add `--positive-label 1` or the "flood" label);
  numeric target with many values -> regression (the score is scaled 0-1 and cut into
  low <25 %, medium <50 %, high <75 %, critical; those cut-offs are display bands only).
* The script profiles the data, holds out 20 % as a test set, picks the best model by
  cross-validation on the other 80 %, compares with a do-nothing baseline, and writes the
  model card (metrics, features, limits) next to the model. Re-run it to retrain.
* Use `--synthetic` for generated test data. The app then labels everything SYNTHETIC.
* The model's inputs must be things a person can type for an area (rainfall, river level,
  elevation ...). Pick feature columns with `--features` if the CSV has others.
