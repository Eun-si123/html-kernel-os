a = [7, 3, 9, 1, 4, 8, 2, 6]
for i in range(8):
    for j in range(7):
        if a[j] > a[j + 1]:
            a[j], a[j + 1] = a[j + 1], a[j]
for value in a:
    print(value)
