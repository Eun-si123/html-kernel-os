count = 0
largest = 0
for n in range(2, 50):
    flag = True
    for d in range(2, 8):
        if d < n and n % d == 0:
            flag = False
    if flag:
        count += 1
        largest = n
print(count)
print(largest)
