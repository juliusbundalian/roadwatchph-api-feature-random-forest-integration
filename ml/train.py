import os
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
import joblib

def generate_synthetic_data(n_samples=500):
    np.random.seed(42)
    # Pothole dimensions
    depth_cm = np.random.uniform(1.0, 15.0, n_samples)
    diameter_cm = np.random.uniform(5.0, 100.0, n_samples)
    area_cm2 = np.random.uniform(20.0, 8000.0, n_samples)
    
    # Logic for repair method
    # 0: scaling, 1: cold_mix, 2: hot_mix, 3: blocking
    methods = []
    labor_costs = []
    
    for d, dia, a in zip(depth_cm, diameter_cm, area_cm2):
        if d < 3.0:
            method = "scaling"
            base_labor = 500.0
        elif d < 7.0:
            method = "cold_mix"
            base_labor = 1200.0
        elif d < 11.0:
            method = "hot_mix"
            base_labor = 2500.0
        else:
            method = "blocking"
            base_labor = 4000.0
            
        # Add some noise to classification
        if np.random.rand() < 0.1:
            method = np.random.choice(["scaling", "cold_mix", "hot_mix", "blocking"])
            
        methods.append(method)
        
        # Labor cost depends on size and depth + noise
        cost = base_labor + (d * 50) + (a * 0.1) + np.random.normal(0, 100)
        labor_costs.append(max(200.0, round(cost, 2)))
        
    df = pd.DataFrame({
        "depth_cm": depth_cm,
        "diameter_cm": diameter_cm,
        "area_cm2": area_cm2,
        "repair_method": methods,
        "labor_cost": labor_costs
    })
    return df

def train_models():
    print("Generating synthetic pothole data...")
    df = generate_synthetic_data(1000)
    
    X = df[["depth_cm", "diameter_cm", "area_cm2"]]
    y_method = df["repair_method"]
    y_cost = df["labor_cost"]
    
    print("Training Random Forest Classifier for repair_method...")
    clf = RandomForestClassifier(n_estimators=100, random_state=42)
    clf.fit(X, y_method)
    
    print("Training Random Forest Regressor for labor_cost...")
    reg = RandomForestRegressor(n_estimators=100, random_state=42)
    reg.fit(X, y_cost)
    
    # Save models
    os.makedirs("ml/models", exist_ok=True)
    joblib.dump(clf, "ml/models/repair_method_model.joblib")
    joblib.dump(reg, "ml/models/labor_cost_model.joblib")
    print("Models saved successfully in ml/models/")

if __name__ == "__main__":
    train_models()
